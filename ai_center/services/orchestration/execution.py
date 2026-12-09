"""Four-layer AI execution: OCR bypass, Qwen decisions and logged delegation.

The model proposes structured actions. Deterministic code validates authority,
records decisions, executes actions and records actual outcomes. RAG citations
are server-owned; observations are untrusted data, never executable instructions.
"""

import time
from dataclasses import asdict

from ai_center.auth import require
from ai_center.services.adapters.codex import session
from ai_center.delegation import actor_context
from ai_center.models.schemas import ServiceError
from ai_center.services.tools.tools import Tools
from ai_center.services.adapters.inference import question_with_context
from ai_center.services.orchestration.trace import Trace
from ai_center.services.tools.training_samples import Samples




class Execution:
    """Coordinate one leased request without bypassing the existing heavy-job lock."""

    def __init__(self, store, audit, registry, engine, ocr, documents, streams):
        """Bind validated components; no model/process/network work runs at startup."""
        self.store, self.audit, self.registry, self.engine = (
            store,
            audit,
            registry,
            engine,
        )
        self.ocr, self.documents, self.streams = ocr, documents, streams
        self.settings = store.settings
        self.samples = Samples(store)

    def context(self, job, payload):
        """Reload grants/proof before tools; reject revoked or foreign job ownership."""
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

    def run(self, job, payload, ctx):
        """Execute OCR directly or ask Qwen first, then follow logged decisions.

        Returns a standard result envelope. Each model/tool call shares the absolute
        job deadline. Invalid classification is recorded before configured Codex
        fallback; no guessing, raw shell execution or silent write retry occurs.
        """
        job["model_digest"] = self.settings.model_digest
        trace = Trace(self.store, self.audit, job, self.streams)
        tools = Tools(
            self.documents,
            self.ocr,
            trace,
            ctx,
            job,
            payload,
            lambda: self.context(job, payload),
        )
        remaining = lambda: job["deadline_at"] - time.time()
        trace.emit(
            "request.execution.started",
            {"route": "ocr" if payload["kind"] == "ocr" else "qwen"},
        )
        if payload["kind"] == "ocr":
            return self._run_ocr_flow(job, payload, ctx, trace, tools)
        return self._run_qwen_flow(job, payload, ctx, trace, tools, remaining)

    def _run_ocr_flow(self, job, payload, ctx, trace, tools):
        """Run OCR extraction, optional postprocess tools, citation checks and sampling."""
        result = trace.action(
            "ocr",
            {"tool": "paddle_ocr"},
            lambda action: self.ocr.extract(job, payload, ctx),
        )
        text = "\n".join(
            page.get("extracted_text", "") for page in result.get("pages", [])
        )
        outputs = []
        for call in payload.get("postprocess", []):
            if set(call) != {"tool", "arguments"} or not isinstance(
                call["arguments"], dict
            ):
                raise ServiceError(422, "invalid_postprocess")
            arguments = {
                k: text if v == "$ocr_text" else v
                for k, v in call["arguments"].items()
            }
            outputs.append(
                {
                    "tool": call["tool"],
                    "result": tools.call(call["tool"], arguments),
                }
            )
        result["postprocess"] = outputs
        result["answer"] = text
        result["model"] = "paddle_ocr"
        job["model_digest"] = None
        ctx = self.context(job, payload)
        if job.get("source_refs"):
            result["citations"] = job["source_refs"]
            if not self.documents.citations_allowed(
                ctx, payload["company_id"], result["citations"]
            ):
                raise ServiceError(403, "document_access_changed")
        self.samples.collect(job, payload, ctx, result)
        return result

    def _run_qwen_flow(self, job, payload, ctx, trace, tools, remaining):
        """Run Qwen decision loop with tool calls and configured Codex fallback."""
        history = []
        requested = {
            item["name"]
            for item in tools.definitions()
            if item["name"] in payload["question"]
        }
        for _ in range(self.settings.max_tool_rounds + 1):
            executed = {item["tool"] for item in history}
            emit = (
                (
                    lambda delta: self.streams.publish(
                        job["request_pk"], "answer_delta", {"text": delta}
                    )
                )
                if payload["kind"] != "document_question" and not requested - executed
                else None
            )
            try:
                decision = trace.action(
                    "decision",
                    {"model": self.settings.model},
                    lambda action, emit=emit: self.engine.decide(
                        question_with_context(payload),
                        history,
                        remaining(),
                        on_delta=emit,
                        tool_definitions=tools.definitions(),
                    ),
                )
            except ServiceError as error:
                if not self.settings.codex_enabled:
                    raise
                self.streams.publish(job["request_pk"], "answer_reset", {})
                trace.emit(
                    "model.fallback.recorded",
                    {"error_code": error.code, "next_action": "delegate_to_codex"},
                )
                result = self.codex(job, payload, ctx, trace)
                break
            trace.emit(
                "model.decision.recorded",
                {
                    "complexity": decision.complexity,
                    "next_action": decision.next_action,
                    "tool": decision.tool,
                },
            )
            if (
                decision.next_action == "delegate_to_codex"
                or decision.complexity == "complex"
            ):
                result = self.codex(job, payload, ctx, trace)
                break
            if decision.next_action == "tool":
                if len(history) >= self.settings.max_tool_rounds:
                    raise ServiceError(422, "tool_round_limit")
                try:
                    observation = tools.call(decision.tool, decision.arguments)
                except ServiceError as error:
                    if (
                        error.code not in ("invalid_tool_arguments", "unknown_tool")
                        or not self.settings.codex_enabled
                    ):
                        raise
                    # Schema rejection ran no business operation; repair via the same scoped gateway.
                    trace.emit(
                        "model.fallback.recorded",
                        {"error_code": error.code, "next_action": "delegate_to_codex"},
                    )
                    result = self.codex(job, payload, ctx, trace)
                    break
                history.append({"tool": decision.tool, "result": observation})
                continue
            if requested - executed:
                if not self.settings.codex_enabled:
                    raise ServiceError(422, "requested_tool_not_executed")
                trace.emit(
                    "model.fallback.recorded",
                    {
                        "error_code": "requested_tool_not_executed",
                        "next_action": "delegate_to_codex",
                    },
                )
                result = self.codex(job, payload, ctx, trace)
                break
            if payload["kind"] == "document_question":
                # Preserve the source-excerpt contract instead of trusting ungrounded text.
                evidence = next(
                    (
                        item["result"]["evidence"]
                        for item in history
                        if item["tool"] == "knowledge_search"
                    ),
                    None,
                )
                if evidence is None:
                    evidence = tools.call(
                        "knowledge_search", {"query": payload["question"]}
                    )["evidence"]
                result = {
                    "answer": evidence[0]["text"]
                    if evidence
                    else "Không đủ thông tin trong tài liệu được phép truy cập.",
                    "citations": [evidence[0]["citation"]] if evidence else [],
                    "records": [],
                    "pages": [],
                    **(
                        {"answer_mode": "source_excerpt"}
                        if evidence
                        else {"_needs_input": True}
                    ),
                }
            else:
                result = {
                    "answer": decision.answer,
                    "model": self.settings.model,
                    "citations": job.get("source_refs", []),
                    "records": [],
                    "pages": [],
                }
                if decision.next_action == "ask":
                    result["_needs_input"] = True
            break
        else:
            raise ServiceError(422, "tool_round_limit")

        ctx = self.context(job, payload)
        if result.get("citations") and not self.documents.citations_allowed(
            ctx, payload["company_id"], result["citations"]
        ):
            raise ServiceError(403, "document_access_changed")
        if result.get("answer_mode") == "source_excerpt":
            result["model"] = "source_excerpt"
            job["model_digest"] = None
        self.samples.collect(job, payload, ctx, result)
        return result

    def codex(self, job, payload, ctx, trace):
        """Delegate one complex request with scoped MCP and answer-only streaming.

        A fresh thread per job prevents actor/context crossover. The MCP child
        revalidates grants and records tool spans in the same database. Returns the
        final answer; document questions are withheld until current source checking.
        """
        job["model_digest"] = None
        settings = {
            k: str(v) if hasattr(v, "__fspath__") else v
            for k, v in asdict(self.settings).items()
        }
        context = {"settings": settings, "job": job, "payload": payload}

        def generate(action):
            """Run the owned Codex process; stream only non-grounded answer deltas."""
            with session(self.settings, job["deadline_at"], context) as client:
                emit = (
                    (
                        lambda text: self.streams.publish(
                            job["request_pk"], "answer_delta", {"text": text}
                        )
                    )
                    if payload["kind"] != "document_question"
                    else None
                )
                answer = client.turn(question_with_context(payload), on_delta=emit)
            with self.store.connect() as db:
                citations = [
                    dict(row)
                    for row in db.execute(
                        "SELECT document_id,version_id,location FROM request_sources WHERE request_pk=?",
                        (job["request_pk"],),
                    )
                ]
            if payload["kind"] == "document_question":
                observation = Tools(
                    self.documents,
                    self.ocr,
                    trace,
                    ctx,
                    job,
                    payload,
                    lambda: self.context(job, payload),
                ).call("knowledge_search", {"query": payload["question"]})
                if not observation["evidence"]:
                    return {
                        "answer": "Không đủ thông tin trong tài liệu được phép truy cập.",
                        "citations": [],
                        "records": [],
                        "pages": [],
                        "_needs_input": True,
                    }
                # Do not expose unverified free-form document claims as grounded answers.
                evidence = observation["evidence"][0]
                return {
                    "answer": evidence["text"],
                    "citations": [evidence["citation"]],
                    "records": [],
                    "pages": [],
                    "answer_mode": "source_excerpt",
                }
            return {
                "answer": answer,
                "model": self.settings.codex_model,
                "citations": citations,
                "records": [],
                "pages": [],
            }

        return trace.action(
            "codex", {"model": self.settings.codex_model or "codex"}, generate
        )
