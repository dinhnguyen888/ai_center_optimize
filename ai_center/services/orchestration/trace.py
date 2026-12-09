"""Durable structured AI decisions and action spans, separate from private content.

A span names one model/tool action; parent_span_id links causality. Decision events
record explicit structured outputs, not internal reasoning. Audit outbox writes
share the transaction with trace events, before any external action is started.
"""

import json
import time
from uuid import uuid4

from ai_center.models.schemas import ServiceError

SAFE = {
    "action",
    "complexity",
    "next_action",
    "tool",
    "model",
    "status",
    "error_code",
    "duration_ms",
    "attempt",
    "record_ids",
    "policy",
    "route",
    "event_seq",
}


class Trace:
    """Bind a job to its required durable audit and optional public progress stream."""

    def __init__(self, store, audit, job, streams=None):
        """Bind server-owned components and leased job; no data or model is read."""
        self.store, self.audit, self.job, self.streams = store, audit, job, streams

    def emit(self, event, metadata=None, span_id=None, parent_span_id=None):
        """Commit allowlisted event metadata and audit intent, then publish progress.

        event is a server-defined name; metadata must contain only SAFE keys.
        Returns a span UUID for subsequent start/completion links. Persistence
        failure prevents the caller's next action. Prompt/argument/result content
        must never enter metadata; values are bounded to prevent oversized logs.
        """
        metadata = {k: v for k, v in (metadata or {}).items() if k in SAFE}
        serialized = json.dumps(metadata, ensure_ascii=False)
        if len(serialized.encode()) > 8192:
            raise ServiceError(503, "trace_size_limit")
        self.audit.guard()
        span_id = span_id or str(uuid4())
        event_id, now = str(uuid4()), time.time()
        with self.store.connect() as db:
            if event == "tool.decision.recorded":
                # Share the tool budget across in-process calls and Codex MCP children.
                db.execute("BEGIN IMMEDIATE")
                count = db.execute(
                    "SELECT count(*) FROM trace_events WHERE request_pk=? AND event='tool.decision.recorded'",
                    (self.job["request_pk"],),
                ).fetchone()[0]
                if count >= self.store.settings.max_tool_rounds:
                    raise ServiceError(422, "tool_round_limit")
            if parent_span_id is None and event.endswith("decision.recorded"):
                previous = db.execute(
                    "SELECT span_id FROM trace_events WHERE request_pk=? ORDER BY seq DESC LIMIT 1",
                    (self.job["request_pk"],),
                ).fetchone()
                parent_span_id = previous[0] if previous else None
            seq = db.execute(
                "INSERT INTO trace_events(event_id,request_pk,timestamp,span_id,parent_span_id,event,metadata) VALUES(?,?,?,?,?,?,?)",
                (
                    event_id,
                    self.job["request_pk"],
                    now,
                    span_id,
                    parent_span_id,
                    event,
                    serialized,
                ),
            ).lastrowid
            audit_event = {
                "event_id": event_id,
                "timestamp": now,
                "tenant": self.job["tenant_id"],
                "subject": self.job["subject_id"],
                "request": {
                    "request_pk": self.job["request_pk"],
                    "request_id": self.job["request_id"],
                },
                "stage": event,
                "span_id": span_id,
                "parent_span_id": parent_span_id,
                "seq": seq,
                "metadata": metadata,
            }
            db.execute(
                "INSERT INTO audit_outbox(event_id,timestamp,request_pk,serialized_redacted_event) VALUES(?,?,?,?)",
                (event_id, now, self.job["request_pk"], json.dumps(audit_event)),
            )
        if self.streams:
            self.streams.publish(
                self.job["request_pk"],
                "progress",
                dict(event=event, seq=seq, span_id=span_id, **metadata),
            )
        return span_id

    def action(self, name, metadata, callback, parent=None):
        """Record a requested action before callback and its actual outcome afterward.

        callback takes the generated action/span ID for idempotent remote tools.
        Returns callback's result. No automatic retry occurs. On transport timeouts
        callers use outcome_unknown for writes instead of asserting no side effect.
        """
        metadata = dict(metadata, action=name)
        if parent is None:
            with self.store.connect() as db:
                previous = db.execute(
                    "SELECT span_id FROM trace_events WHERE request_pk=? ORDER BY seq DESC LIMIT 1",
                    (self.job["request_pk"],),
                ).fetchone()
            parent = previous[0] if previous else None
        span = self.emit("action.requested", metadata, parent_span_id=parent)
        self.emit("action.started", metadata, span, parent)
        started = time.monotonic()
        try:
            result = callback(span)
        except Exception as error:
            code = error.code if isinstance(error, ServiceError) else "action_failed"
            self.emit(
                "action.unknown" if code == "outcome_unknown" else "action.failed",
                dict(
                    metadata,
                    error_code=code,
                    duration_ms=round((time.monotonic() - started) * 1000),
                ),
                span,
                parent,
            )
            raise
        if isinstance(result, dict) and isinstance(result.get("records"), list):
            metadata = dict(
                metadata,
                record_ids=[
                    row.get("id") for row in result["records"] if isinstance(row, dict)
                ][:100],
            )
        self.emit(
            "action.completed",
            dict(metadata, duration_ms=round((time.monotonic() - started) * 1000)),
            span,
            parent,
        )
        return result
