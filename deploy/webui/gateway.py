"""Narrow OpenAI adapter. Only the gateway can read the dedicated CECA key."""
import json
import os
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from starlette.responses import StreamingResponse

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)


@app.get("/v1/models")
def models():
    return {"object": "list", "data": [
        {"id": "ceca", "object": "model", "owned_by": "ceca", "created": 0}]}


def normalize(body):
    if not isinstance(body, dict) or body.get("model") != "ceca":
        raise HTTPException(400, "Unknown model")
    messages = body.get("messages")
    stream = body.get("stream", False)
    if (not isinstance(messages, list) or not 1 <= len(messages) <= 24
            or type(stream) is not bool or any(
                not isinstance(m, dict) or m.get("role") not in ("user", "assistant", "system")
                or not isinstance(m.get("content"), str) for m in messages)):
        raise HTTPException(400, "Expected 1-24 text messages")
    return {"messages": [{"role": m["role"], "content": m["content"]} for m in messages],
            "workspace_id": os.getenv("CECA_WORKSPACE", "default"), "stream": stream}


@app.post("/v1/chat/completions")
async def chat(request: Request):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 65536:
            raise HTTPException(413)
        raw.extend(chunk)
    try:
        payload = normalize(json.loads(raw))
    except (ValueError, RecursionError):
        raise HTTPException(400, "Invalid JSON") from None
    key = Path("/run/secrets/chat_key").read_text(encoding="utf8").strip()
    client = httpx.AsyncClient(timeout=260, trust_env=False)
    try:
        upstream = await client.send(client.build_request(
            "POST", "http://api:8000/api/v1/chat/completions", json=payload,
            headers={"Host": "localhost", "Authorization": "Bearer " + key}), stream=True)
    except httpx.HTTPError:
        await client.aclose()
        raise HTTPException(502, "CECA unavailable") from None
    if upstream.status_code != 200:
        await client.aclose()
        raise HTTPException(upstream.status_code, "CECA rejected the request")

    async def chunks():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(chunks(), media_type="text/event-stream" if payload["stream"] else "application/json")
