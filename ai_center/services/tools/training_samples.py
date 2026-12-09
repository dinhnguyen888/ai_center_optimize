"""Separate redacted AI examples with explicit human review before fine-tuning.

Audit metadata proves what executed; a sample preserves permitted question/answer
content and provenance. A successful operation is not an approved training label.
Only explicitly opted-in registry actors are collected; samples have own retention.
"""

import hashlib
import json
import re
import time
from uuid import uuid4

from ai_center.auth import require
from ai_center.models.schemas import ServiceError


def redact(value):
    """Recursively redact common credentials/contact strings in bounded JSON content.

    This is defense in depth, not semantic anonymization. Returns a new object.
    Sensitive key fields are omitted; external training export still needs review.
    """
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
    """Manage private sample revisions; never add content to audit metadata."""

    def __init__(self, store):
        """Bind the migrated store without collecting any source content."""
        self.store, self.settings = store, store.settings

    def collect(self, job, payload, ctx, result):
        """Collect an opted-in bounded example after successful workflow handling.

        job/payload/context/result are server-validated. Requires both the operator
        switch and sample_collect role. Records redacted content in private SQLite,
        pending review; returns a sample ID or None when not eligible. IO failure
        propagates and is not misreported as a successful collection.
        """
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
                "classifier_model": None
                if payload["kind"] == "ocr"
                else self.settings.model,
                "classifier_digest": None
                if payload["kind"] == "ocr"
                else self.settings.model_digest,
                "prompt_version": "workflow-v2",
            }
        )
        serialized = json.dumps(content, ensure_ascii=False, sort_keys=True)
        revision = hashlib.sha256(serialized.encode()).hexdigest()
        sample_id, now = str(uuid4()), time.time()
        with self.store.connect() as db:
            db.execute(
                """INSERT INTO training_samples(sample_id,request_pk,tenant_id,company_id,subject_id,source_revision,content,created_at,expires_at)
              VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(request_pk) DO NOTHING""",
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
        """Return at most 100 permitted samples to an explicit dataset administrator."""
        require(ctx, "dataset_admin")
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT * FROM training_samples WHERE tenant_id=? AND review_state=? AND expires_at>? ORDER BY created_at LIMIT 100",
                (ctx["tenant_id"], state, time.time()),
            ).fetchall()
        return [
            dict(r, content=json.loads(r["content"]))
            for r in rows
            if r["company_id"] in ctx["allowed_company_ids"]
        ]

    def review(self, ctx, sample_id, review):
        """Commit an explicit reviewer decision for a currently scoped sample.

        review is a validated SampleReview; corrected answers replace labels only
        for approved export, never rewrite the observed answer or original audit.
        Returns updated status, or denies foreign/expired samples. Audit intent is
        committed with the review, without copying corrected content into logs.
        """
        require(ctx, "dataset_admin")
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM training_samples WHERE sample_id=? AND tenant_id=? AND expires_at>?",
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
                "UPDATE training_samples SET review_state=?,reviewed_by=?,reviewed_at=?,review_reason=?,corrected_answer=? WHERE sample_id=?",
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
        """Return approved current-scope labels as independent JSONL records.

        ctx must hold dataset_admin and current content roles. Expired or revoked
        source citations are excluded. Each row includes stable sample provenance;
        pending/rejected samples and observed incorrect answers are never promoted.
        """
        require(ctx, "dataset_admin")
        from ai_center.services.rag.documents import Documents

        documents = Documents(self.store, None, None, None)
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
        """Expire sample content independently from immutable retained audit metadata."""
        with self.store.connect() as db:
            db.execute(
                "DELETE FROM training_samples WHERE expires_at<=?", (time.time(),)
            )
