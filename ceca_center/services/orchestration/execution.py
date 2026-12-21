import json
import time
from dataclasses import asdict

from ceca_center.auth import require
from ceca_center.delegation import actor_context
from ceca_center.models.schemas import ServiceError
from ceca_center.services.adapters.codex import session
from ceca_center.services.adapters.inference import question_with_context
from ceca_center.services.adapters.prompts import system_prompt
from ceca_center.services.orchestration.classifier import DifficultyClassifier
from ceca_center.services.orchestration.trace import Trace
from ceca_center.services.tools.tools import Tools
from ceca_center.services.tools.training_samples import Samples


class Execution:
    def __init__(self, store, audit, registry, engine, documents, streams):
        self.store, self.audit, self.registry = store, audit, registry
        self.engine, self.documents, self.streams = engine, documents, streams
        self.settings = store.settings
        self.classifier = DifficultyClassifier(self.settings)
        self.samples = Samples(store)
        self.a2a = None
        with store.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS clarifications (
              request_pk TEXT PRIMARY KEY REFERENCES requests(request_pk) ON DELETE
              CASCADE,
              question TEXT NOT NULL, attempts INTEGER NOT NULL, expires_at DOUBLE PRECISION
              NOT NULL)""")

    def context(self, job, payload):
        ctx = actor_context(
            self.registry.resolve(job["credential_digest"]),
            payload.get("_actor_proof"),
            self.settings,
        )
        if (
            ctx["tenant_id"] != job["tenant_id"]
            or ctx["subject_id"] != job["subject_id"]
        ):
            raise ServiceError(403, "access_revoked")
        require(ctx, "service_user", payload["company_id"])
        return ctx

    def prepare_payload(self, payload, ctx):
        payload = dict(payload)
        payload["_clarification_attempt"] = 0
        previous_id = payload.get("reply_to")
        if not previous_id:
            return payload
        old = self.store.get(ctx, previous_id)
        if old["state"] != "needs_input":
            raise ServiceError(409, "conversation_not_waiting")
        old_scope = json.loads(old["payload"])
        if old_scope.get("company_id") != payload["company_id"]:
            raise ServiceError(403, "conversation_scope_changed")
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM clarifications WHERE request_pk=%s", (old["request_pk"],)
            ).fetchone()
        if not row or row["expires_at"] <= time.time():
            raise ServiceError(410, "conversation_expired")
        if row["attempts"] >= self.settings.clarification_limit:
            raise ServiceError(422, "clarification_limit")
        if old_scope.get("sale_order_id") != payload.get("sale_order_id"):
            raise ServiceError(409, "conversation_order_changed")
        payload["question"] = row["question"] + "\nBổ sung: " + payload["question"]
        if len(payload["question"]) > 4000:
            raise ServiceError(422, "conversation_context_limit")
        payload["_clarification_attempt"] = row["attempts"]
        return payload

    def codex_context(self, job, payload):
        from psycopg.conninfo import conninfo_to_dict, make_conninfo

        settings = {
            k: str(v) if hasattr(v, "__fspath__") else v
            for k, v in asdict(self.settings).items()
            if k != "database_url" and not k.endswith(("_secret", "_api_key"))
        }
        connection = conninfo_to_dict(self.settings.database_url)
        connection.pop("password", None)
        connection.pop("sslpassword", None)
        settings["database_url"] = make_conninfo(**connection)
        return {"settings": settings, "job": job, "payload": payload}

    def run_codex(self, question, job, payload, trace):

        def execute(span):
            context = self.codex_context(dict(job, parent_span_id=span), payload)
            with session(self.settings, job["deadline_at"], context) as client:
                raw = client.turn(
                    system_prompt(self.settings, "codex_single") + "\n" + question,
                    schema={
                        "type": "object",
                        "properties": {"answer": {"type": "string"}},
                        "required": ["answer"],
                        "additionalProperties": False,
                    },
                )
            try:
                value = json.loads(raw)
                if set(value) != {"answer"} or not isinstance(value["answer"], str):
                    raise ValueError()
            except (ValueError, TypeError):
                raise ServiceError(503, "codex_invalid_answer") from None
            with self.store.connect() as db:
                citations = [
                    dict(row)
                    for row in db.execute(
                        "SELECT document_id,version_id,location FROM request_sources "
                        "WHERE request_pk=%s",
                        (job["request_pk"],),
                    )
                ]
            return dict(
                answer=value["answer"],
                model=self.settings.codex_model,
                records=[],
                citations=citations,
            )

        return trace.action(
            "codex.single", {"model": self.settings.codex_model}, execute
        )

    def run(self, job, payload, ctx):
        trace = Trace(self.store, self.audit, job, self.streams)
        ctx = self.context(job, payload)
        question = question_with_context(payload)

        decision = trace.action(
            "routing",
            {"model": "tfidf-logistic-regression"},
            lambda _: self.classifier.classify(question),
        )
        difficulty = decision["difficulty"]
        training_steps = []
        trace.emit(
            "routing.decision.recorded",
            {"route": difficulty, "confidence": decision["confidence"]},
        )

        if difficulty == "uncertain":
            result = {
                "answer": (
                    "Mình chưa xác định rõ yêu cầu. Bạn mô tả chi tiết hơn "
                    "việc cần làm và kết quả mong muốn nhé."
                ),
                "model": "routing-template",
                "records": [],
                "citations": [],
                "_needs_input": True,
            }
        else:
            tools = Tools(
                self.documents,
                trace,
                ctx,
                job,
                payload,
                lambda: self.context(job, payload),
            )

            if difficulty == "simple":
                job["model_digest"] = self.settings.model_digest
                history = []
                for _ in range(self.settings.max_tool_rounds + 1):
                    visible_tools = tools.definitions()
                    action = trace.action(
                        "qwen",
                        {"model": self.settings.model},
                        lambda _: self.engine.decide(
                            question,
                            history,
                            job["deadline_at"] - time.time(),
                            tool_definitions=visible_tools,
                        ),
                    )
                    trace.emit(
                        "model.decision.recorded",
                        {"next_action": action.next_action, "tool": action.tool},
                    )

                    if (
                        self.settings.collect_samples
                        and "sample_collect" in ctx["role_ids"]
                    ):
                        training_steps.append(
                            {
                                "roles": list(ctx["role_ids"]),
                                "tool_names": [item["name"] for item in visible_tools],
                                "observations": list(history),
                                "expected": {
                                    "next_action": action.next_action,
                                    "tool": action.tool,
                                    "arguments": getattr(action, "arguments", {}),
                                    "answer": action.answer,
                                },
                            }
                        )

                    if action.next_action == "tool":
                        observation = tools.call(action.tool, action.arguments)
                        history.append({"tool": action.tool, "result": observation})
                        continue
                    if action.next_action not in ("answer", "ask"):
                        raise ServiceError(422, "unexpected_agent_delegation")
                    result = {
                        "answer": action.answer,
                        "model": self.settings.model,
                        "records": [],
                        "citations": job.get("source_refs", []),
                    }
                    if action.next_action == "ask":
                        result["_needs_input"] = True
                    break
                else:
                    raise ServiceError(422, "tool_round_limit")
            elif difficulty == "hard":
                result = self.run_codex(question, job, payload, trace)
            elif difficulty == "very_hard":
                if self.a2a is None:
                    raise ServiceError(503, "a2a_not_configured")
                result = trace.action(
                    "a2a.delegate",
                    {},
                    lambda span: self.a2a.delegate(
                        dict(job, parent_span_id=span), payload, trace
                    ),
                )
            else:
                raise ServiceError(503, "routing_invalid")

            ctx = self.context(job, payload)
            if result.get("citations") and not self.documents.citations_allowed(
                ctx, payload["company_id"], result["citations"]
            ):
                raise ServiceError(403, "document_access_changed")
            answer = result.get("answer")
            if (
                not isinstance(answer, str)
                or not answer.strip()
                or len(answer.encode()) > 65536
            ):
                raise ServiceError(503, "invalid_answer")

            for start in range(0, len(answer), 1000):
                self.streams.publish(
                    job["request_pk"],
                    "answer_delta",
                    {"text": answer[start : start + 1000]},
                )
        if result.get("_needs_input"):
            attempts = payload.get("_clarification_attempt", 0) + 1
            if attempts > self.settings.clarification_limit:
                raise ServiceError(422, "clarification_limit")
            with self.store.connect() as db:
                db.execute(
                    "INSERT INTO clarifications VALUES(%s,%s,%s,%s) ON CONFLICT(request_pk) DO UPDATE SET question=excluded.question, attempts=excluded.attempts, expires_at=excluded.expires_at",
                    (
                        job["request_pk"],
                        payload["question"],
                        attempts,
                        time.time() + 86400,
                    ),
                )
        self.samples.collect(job, payload, ctx, result, decision, training_steps)
        return result
