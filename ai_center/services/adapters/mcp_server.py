"""Private stdio MCP server exposing per-job AI tools to the Codex CLI.

MCP means Model Context Protocol. The parent writes a private context file with
server-owned settings/job metadata. Each tool call reloads current authorization
and uses the same durable trace and tool gateway as Qwen and OCR workflows.
"""

import argparse
import json
import sys
from dataclasses import fields
from pathlib import Path

from ai_center.settings import Settings
from ai_center.models.schemas import ServiceError


def main():
    """Serve bounded newline JSON-RPC on stdio for one private Codex job.

    --context is a 0600 file created by the parent adapter. Returns only MCP
    responses on stdout; no keys/context are printed. Child initialization creates
    no worker/lifespan. Requests cannot override actor/company/settings. EOF exits.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--context", required=True, type=Path)
    args = parser.parse_args()
    if args.context.is_symlink() or args.context.stat().st_mode & 0o077:
        raise SystemExit("Unsafe job context")
    value = json.loads(args.context.read_text())
    defaults = Settings()
    values = value["settings"]
    for field in fields(Settings):
        if isinstance(getattr(defaults, field.name), Path):
            values[field.name] = Path(values[field.name])
    from ai_center.main import create_app
    from ai_center.services.tools.tools import Tools
    from ai_center.services.orchestration.trace import Trace

    app = create_app(Settings(**values))
    execution = app.state.execution
    job, payload = value["job"], value["payload"]
    trace = Trace(app.state.store, app.state.audit, job)
    gateway = Tools(
        app.state.documents,
        app.state.ocr,
        trace,
        execution.context(job, payload),
        job,
        payload,
        lambda: execution.context(job, payload),
    )
    while True:
        line = sys.stdin.buffer.readline(131073)
        if not line:
            return
        if len(line) > 131072:
            return
        message = json.loads(line)
        if "id" not in message:
            continue
        method, params = message.get("method"), message.get("params", {})
        try:
            if method == "initialize":
                result = {
                    "protocolVersion": params.get("protocolVersion", "2025-03-26"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "ai-center-tools", "version": "0.2.0"},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                gateway.ctx = execution.context(job, payload)
                result = {"tools": gateway.definitions()}
            elif method == "tools/call":
                data = gateway.call(params["name"], params.get("arguments", {}))
                result = {
                    "content": [
                        {"type": "text", "text": json.dumps(data, ensure_ascii=False)}
                    ],
                    "structuredContent": data,
                    "isError": False,
                }
            else:
                raise ServiceError(422, "unknown_mcp_method")
            response = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        except ServiceError as error:
            response = {
                "jsonrpc": "2.0",
                "id": message["id"],
                "result": {
                    "content": [{"type": "text", "text": error.code}],
                    "isError": True,
                },
            }
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            response = {
                "jsonrpc": "2.0",
                "id": message["id"],
                "error": {"code": -32603, "message": "tool_failed"},
            }
        print(json.dumps(response), flush=True)


if __name__ == "__main__":
    main()
