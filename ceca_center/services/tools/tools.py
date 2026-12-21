import time

from pydantic import ValidationError

from ceca_center.auth import require
from ceca_center.models.schemas import ServiceError
from ceca_center.models.tool_schemas import (
    DEFINITIONS,
)
from ceca_center.services.adapters import mcp_client
from ceca_center.services.adapters.mcp_config import mcp_server

from . import regex_tools


def portable_schema(model):
    schema = model.model_json_schema()
    definitions = schema.get("$defs", {})

    def expand(value):
        if isinstance(value, list):
            return [expand(v) for v in value]
        if not isinstance(value, dict):
            return value
        if "$ref" in value:
            name = value["$ref"].removeprefix("#/$defs/")
            return expand(
                dict(
                    definitions[name], **{k: v for k, v in value.items() if k != "$ref"}
                )
            )
        return {k: expand(v) for k, v in value.items() if k != "$defs"}

    return expand(schema)


def definitions_for_roles(roles):
    return [
        {
            "name": name,
            "description": description,
            "inputSchema": portable_schema(model),
        }
        for name, (model, role, description) in DEFINITIONS.items()
        if role in roles
    ]


class Tools:
    def __init__(self, documents, trace, ctx, job, payload, refresh=None):
        self.documents, self.trace = documents, trace
        self.ctx, self.job, self.payload, self.refresh = ctx, job, payload, refresh
        self.settings = documents.store.settings

    def definitions(self):
        roles = self.ctx["role_ids"]
        if self.job.get("read_only"):
            roles = [
                role for role in roles if role not in ("odoo_write", "odoo_delete")
            ]
        definitions = definitions_for_roles(roles)
        if any(tool["name"].startswith("odoo_") for tool in definitions):
            enabled = set(mcp_server(self.settings, "odoo")["tools"])
            definitions = [
                tool
                for tool in definitions
                if not tool["name"].startswith("odoo_") or tool["name"] in enabled
            ]
        return definitions

    def call(self, name, arguments):
        tag = name if isinstance(name, str) and name in DEFINITIONS else "unknown_tool"
        self.trace.emit("tool.decision.recorded", {"tool": tag, "next_action": "tool"})

        def execute(action_id, arguments=arguments):
            if self.refresh:
                self.ctx = self.refresh()
            if time.time() >= self.job["deadline_at"]:
                raise ServiceError(504, "deadline_exceeded")
            if name not in DEFINITIONS:
                raise ServiceError(422, "unknown_tool")
            if self.job.get("read_only") and name in mcp_client.WRITE_TOOLS:
                raise ServiceError(403, "agent_read_only")
            model, role, _ = DEFINITIONS[name]
            require(self.ctx, role, self.payload["company_id"])
            if (
                (
                    name
                    in (
                        "odoo_read",
                        "odoo_update_draft",
                        "odoo_delete_draft",
                        "odoo_delivery_status",
                        "odoo_invoice_status",
                        "odoo_add_order_line",
                        "odoo_update_order_line",
                        "odoo_delete_order_line",
                        "odoo_send_quotation",
                    )
                    and isinstance(arguments, dict)
                    and self.payload.get("sale_order_id")
                )
                and "order_id" not in arguments
                and "name" not in arguments
            ):
                arguments = dict(arguments, order_id=self.payload["sale_order_id"])
            try:
                values = model.model_validate(arguments).model_dump(
                    exclude_none=True, mode="json"
                )
            except (ValidationError, TypeError):
                raise ServiceError(422, "invalid_tool_arguments") from None
            if name in mcp_client.WRITE_TOOLS:
                with self.documents.store.connect() as db:
                    unknown = db.execute(
                        (
                            "SELECT 1 FROM trace_events WHERE request_pk=%s AND "
                            "event='action.unknown' LIMIT 1"
                        ),
                        (self.job["request_pk"],),
                    ).fetchone()
                if unknown:
                    raise ServiceError(409, "write_reconciliation_required")
            seconds = self.job["deadline_at"] - time.time()
            if name == "knowledge_search":
                if self.settings.qdrant_url:
                    from ceca_center.services.rag.vector_store import Vectors

                    rows = Vectors(self.documents).search(
                        self.ctx,
                        self.payload["company_id"],
                        values["query"],
                        self.job["deadline_at"],
                    )
                else:
                    rows = self.documents.retrieve(
                        self.ctx, self.payload["company_id"], values["query"]
                    )
                citations = [
                    {
                        "document_id": r["document_id"],
                        "version_id": r["version_id"],
                        "location": r["page_or_section"],
                    }
                    for r in rows
                ]
                self.job.setdefault("source_refs", []).extend(citations)
                with self.documents.store.connect() as db:
                    for citation in citations:
                        db.execute(
                            "INSERT INTO request_sources VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                            (
                                self.job["request_pk"],
                                citation["document_id"],
                                citation["version_id"],
                                citation["location"],
                            ),
                        )
                return {
                    "evidence": [
                        {"text": r["text"], "citation": c}
                        for r, c in zip(rows, citations)
                    ]
                }
            if name == "regex_extract":
                return regex_tools.extract(
                    self.settings, values["rule"], values["text"], seconds
                )
            return mcp_client.call(
                self.settings,
                self.ctx,
                self.payload["company_id"],
                name,
                values,
                action_id,
                seconds,
            )

        return self.trace.action(tag, {"tool": tag}, execute)
