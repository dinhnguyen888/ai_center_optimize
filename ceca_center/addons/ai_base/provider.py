"""Configured OpenAI-compatible provider; client requests cannot choose URLs/models."""

import asyncio
import json

import httpx
from .metrics import record_usage

from ceca_center.models.schemas import ServiceError
from ceca_center.provider_policy import ProviderPolicy


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return obj


def _invalid_number(value):
    raise ValueError("Invalid JSON number")


def parse_call(raw):
    """Accept exactly one native function call. Never treat assistant text as code."""
    try:
        response = json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid_number)
        choice, = response["choices"]
        if choice.get("finish_reason") not in ("tool_calls", "stop"):
            raise ValueError
        message = choice["message"]
        if message.get("role") != "assistant" or response.get("error"):
            raise ValueError
        call, = message["tool_calls"]
        if call["type"] != "function":
            raise ValueError
        name, args = call["function"]["name"], call["function"]["arguments"]
        if not isinstance(name, str) or not isinstance(args, str) or len(args.encode()) > 8192:
            raise ValueError
        data = json.loads(args, object_pairs_hook=_unique, parse_constant=_invalid_number)
        if not isinstance(data, dict):
            raise ValueError
        record_usage(response.get("usage"))
        return name, data
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
        raise ServiceError(502, "invalid_provider_tool_call") from None


async def bounded_lines(response):
    buffer = bytearray()
    async for chunk in response.aiter_bytes():
        buffer.extend(chunk)
        while (end := buffer.find(b"\n")) >= 0:
            if end > 262144:
                raise ServiceError(502, "provider_frame_limit")
            line = bytes(buffer[:end]).rstrip(b"\r").decode("utf-8")
            del buffer[: end + 1]
            yield line
        if len(buffer) > 262144:
            raise ServiceError(502, "provider_frame_limit")
    if buffer:
        yield bytes(buffer).rstrip(b"\r").decode("utf-8")


class Provider:
    def __init__(self, settings, *, token_field="max_tokens", name="chat.default", policy=None):
        self.name = name
        self.policy = policy or ProviderPolicy.read()
        self.settings = settings
        self.token_field = token_field

    @property
    def headers(self):
        return (
            {"Authorization": "Bearer " + self.settings.provider_api_key}
            if self.settings.provider_api_key
            else {}
        )

    async def choose_tool(self, messages, tools):
        settings = self.settings
        self.policy.check(self.name, url=settings.provider_url, model=settings.provider_model or "")
        if not settings.provider_url or not settings.provider_model:
            raise ServiceError(503, "provider_not_configured")
        payload = {
            "model": settings.provider_model, "messages": messages,
            "tools": tools, "tool_choice": "required", "parallel_tool_calls": False,
            "stream": False, self.token_field: settings.provider_output_tokens,
        }
        try:
            async with httpx.AsyncClient(timeout=settings.deadline_seconds, trust_env=False) as client:
                async with client.stream(
                    "POST", settings.provider_url.rstrip("/") + "/chat/completions",
                    json=payload, headers=self.headers,
                ) as response:
                    if response.status_code != 200:
                        raise ServiceError(502, "provider_rejected_tool_request")
                    data = bytearray()
                    async for block in response.aiter_bytes(16384):
                        data.extend(block)
                        if len(data) > 262144:
                            raise ServiceError(502, "provider_frame_limit")
            return parse_call(data)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise ServiceError(503, "provider_not_connected") from None
        except httpx.HTTPError:
            raise ServiceError(502, "provider_unavailable") from None

    async def tokens(self, messages):
        settings = self.settings
        self.policy.check(self.name, url=settings.provider_url, model=settings.provider_model or "")
        if not settings.provider_url or not settings.provider_model:
            raise ServiceError(503, "provider_not_configured")
        total, done = 0, False
        # A monotonic total deadline also bounds providers that only send heartbeats.
        try:
            async with asyncio.timeout(settings.deadline_seconds):
                async with (
                    httpx.AsyncClient(
                        timeout=httpx.Timeout(settings.deadline_seconds, connect=10),
                        trust_env=False,
                    ) as client,
                    client.stream(
                        "POST",
                        settings.provider_url.rstrip("/") + "/chat/completions",
                        headers=self.headers,
                        json={
                            "model": settings.provider_model,
                            "messages": messages,
                            "stream": True,
                            **({"stream_options": {"include_usage": True}}
                               if self.token_field == "max_completion_tokens" else {}),
                            self.token_field: settings.provider_output_tokens,
                        },
                    ) as response,
                ):
                    if response.status_code != 200:
                        raise ServiceError(502, "provider_rejected_request")
                    if "text/event-stream" not in response.headers.get(
                        "content-type", ""
                    ):
                        raise ServiceError(502, "provider_sse_required")
                    event = []
                    async for line in bounded_lines(response):
                        if len(line.encode()) > 262144:
                            raise ServiceError(502, "provider_frame_limit")
                        if line.startswith("data:"):
                            event.append(line[5:].lstrip())
                            if sum(map(len, event)) > 262144:
                                raise ServiceError(502, "provider_frame_limit")
                        elif not line and event:
                            raw = "\n".join(event)
                            event = []
                            if raw == "[DONE]":
                                done = True
                                break
                            frame = json.loads(raw)
                            record_usage(frame.get("usage"))
                            if frame.get("error"):
                                raise ServiceError(502, "provider_failed")
                            choices = frame.get("choices", [])
                            delta = (
                                choices[0].get("delta", {}).get("content")
                                if choices
                                else None
                            )
                            if isinstance(delta, str) and delta:
                                total += len(delta.encode())
                                if total > 128000:
                                    raise ServiceError(502, "provider_output_limit")
                                yield delta
                    if not done or not total:
                        raise ServiceError(502, "provider_stream_incomplete")
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise ServiceError(503, "provider_not_connected") from None
        except (
            httpx.HTTPError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            IndexError,
        ):
            raise ServiceError(502, "provider_unavailable") from None
        except TimeoutError:
            raise ServiceError(504, "provider_deadline") from None

    def embed(self, texts, seconds):
        self.policy.check_embedding(self.settings.provider_url)
        if not self.settings.provider_url:
            raise ServiceError(503, "provider_not_configured")
        try:
            with httpx.Client(
                timeout=max(0.01, min(seconds, 30)), trust_env=False
            ) as client:
                with client.stream(
                    "POST",
                    self.settings.provider_url.rstrip("/") + "/embeddings",
                    headers=self.headers,
                    json={"model": self.settings.embedding_model, "input": texts},
                ) as response:
                    response.raise_for_status()
                    content = bytearray()
                    for chunk in response.iter_bytes(chunk_size=16384):
                        content.extend(chunk)
                        if len(content) > 2_000_000:
                            raise ValueError()
                    data = json.loads(content)["data"]
                if sorted(row["index"] for row in data) != list(range(len(texts))):
                    raise ValueError()
                return [
                    row["embedding"]
                    for row in sorted(data, key=lambda row: row["index"])
                ]
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            raise ServiceError(503, "embedding_unavailable") from None
