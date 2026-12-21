import hashlib
import json
import re
import time
from uuid import uuid4

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError


def redact(value):
    if isinstance(value, dict):
        return {
            k: redact(v)
            for k, v in value.items()
            if not any(
                x in k.lower()
                for x in (
                    "secret",
                    "password",
                    "credential",
                    "authorization",
                    "actor_proof",
                    "api_key",
                )
            )
        }
    if isinstance(value, list):
        return [redact(v) for v in value[:100]]
    if isinstance(value, str):
        value = re.sub(r"(?i)Bearer\s+\S+", "[REDACTED]", value)
        value = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", "[EMAIL]", value)
        return value[:16000]
    return value


class Samples:
    def __init__(self, store):
        self.store, self.settings = store, store.settings

    def collect(self, job, payload, ctx, result, routing=None, steps=None):
        if (
            not self.settings.collect_samples
            or "sample_collect" not in ctx["role_ids"]
            or not payload.get("question")
        ):
            return None
        content = redact(
            {
                "question": payload["question"],
                "answer": result.get("answer"),
                "citations": result.get("citations", []),
                "records": result.get("records", []),
                "model_id": result.get("model", self.settings.model),
                "model_digest": job.get("model_digest"),
                "sale_order_id": payload.get("sale_order_id"),
                "routing": routing or {},
                "steps": steps or [],
                "classifier_model": "tfidf-logistic-regression",
                "classifier_digest": (
                    hashlib.sha256(self.settings.router_model.read_bytes()).hexdigest()
                    if self.settings.router_model.is_file()
                    else None
                ),
                "prompt_version": "workflow-v3",
            }
        )
        serialized = json.dumps(content, ensure_ascii=False, sort_keys=True)
        revision = hashlib.sha256(serialized.encode()).hexdigest()
        sample_id, now = str(uuid4()), time.time()
        with self.store.connect() as db:
            db.execute(
                """INSERT INTO
              training_samples(sample_id,request_pk,tenant_id,company_id,subject_id,source_revision,content,created_at,expires_at)
              VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(request_pk) DO NOTHING""",
                (
                    sample_id,
                    job["request_pk"],
                    ctx["tenant_id"],
                    payload["company_id"],
                    ctx["subject_id"],
                    revision,
                    serialized,
                    now,
                    now + self.settings.sample_days * 86400,
                ),
            )
        return sample_id

    def list(self, ctx, state="pending"):
        require(ctx, "dataset_admin")
        with self.store.connect() as db:
            rows = db.execute(
                (
                    "SELECT * FROM training_samples WHERE tenant_id=%s AND "
                    "review_state=%s AND expires_at>%s ORDER BY created_at "
                    "LIMIT 100"
                ),
                (ctx["tenant_id"], state, time.time()),
            ).fetchall()
        return [
            dict(r, content=json.loads(r["content"]))
            for r in rows
            if r["company_id"] in ctx["allowed_company_ids"]
        ]

    def review(self, ctx, sample_id, review):
        require(ctx, "dataset_admin")
        with self.store.connect() as db:
            row = db.execute(
                (
                    "SELECT * FROM training_samples WHERE sample_id=%s AND "
                    "tenant_id=%s AND expires_at>%s"
                ),
                (sample_id, ctx["tenant_id"], time.time()),
            ).fetchone()
            if not row:
                raise ServiceError(404, "not_found")
            require(ctx, "dataset_admin", row["company_id"])
            content = json.loads(row["content"])
            if review.state == "approved" and not (
                review.corrected_answer or content.get("answer")
            ):
                raise ServiceError(422, "sample_answer_missing")
            db.execute(
                (
                    "UPDATE training_samples SET "
                    "review_state=%s,reviewed_by=%s,reviewed_at=%s,review_reason=%s,corrected_answer=%s"
                    " WHERE sample_id=%s"
                ),
                (
                    review.state,
                    ctx["subject_id"],
                    time.time(),
                    review.reason,
                    redact(review.corrected_answer),
                    sample_id,
                ),
            )
            self.store.event(
                db,
                {
                    "tenant_id": ctx["tenant_id"],
                    "subject_id": ctx["subject_id"],
                    "stage": "sample_review",
                },
                review.state,
            )
        return {"sample_id": sample_id, "state": review.state}

    def export(self, ctx):
        require(ctx, "dataset_admin")
        from ceca_center.services.rag.documents import Documents

        documents = Documents(self.store, None, None)
        rows = self.list(ctx, "approved")
        records = []
        for row in rows:
            value = row["content"]
            if value.get("citations") and not documents.citations_allowed(
                ctx, row["company_id"], value["citations"]
            ):
                continue
            records.append(
                {
                    "sample_id": row["sample_id"],
                    "source_revision": row["source_revision"],
                    "tenant_id": row["tenant_id"],
                    "company_id": row["company_id"],
                    "messages": [
                        {"role": "user", "content": value["question"]},
                        {
                            "role": "assistant",
                            "content": row["corrected_answer"] or value["answer"],
                        },
                    ],
                    "reviewed_by": row["reviewed_by"],
                    "reviewed_at": row["reviewed_at"],
                }
            )
        return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records)

    def cleanup(self):
        with self.store.connect() as db:
            db.execute(
                "DELETE FROM training_samples WHERE expires_at<=%s", (time.time(),)
            )
