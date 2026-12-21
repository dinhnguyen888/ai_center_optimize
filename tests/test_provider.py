import json
import unittest
from unittest.mock import patch

import httpx

from ceca_center.models.schemas import ServiceError
from ceca_center.addons.ai_base.provider import Provider
from ceca_center.settings import Settings


class Bytes(httpx.AsyncByteStream):
    def __init__(self, parts):
        self.parts = parts

    async def __aiter__(self):
        for part in self.parts:
            yield part


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, body, status=200, headers=None):
        settings = Settings(
            provider_url="http://127.0.0.1:8001/v1", provider_model="configured-model"
        )
        real = httpx.AsyncClient

        def handle(request):
            value = json.loads(request.content)
            self.assertTrue(value["stream"])
            self.assertEqual(value["model"], "configured-model")
            return httpx.Response(
                status,
                headers=headers or {"Content-Type": "text/event-stream"},
                stream=Bytes([body[i : i + 3] for i in range(0, len(body), 3)]),
            )

        with patch(
            "ceca_center.addons.ai_base.provider.httpx.AsyncClient",
            side_effect=lambda **kwargs: real(
                transport=httpx.MockTransport(handle), **kwargs
            ),
        ):
            return [
                token
                async for token in Provider(settings).tokens(
                    [{"role": "user", "content": "Hello"}]
                )
            ]

    async def test_incremental_unicode_sse_with_done(self):
        event = json.dumps(
            {"choices": [{"delta": {"content": "Tiếng Việt 👩🏽‍💻"}}]},
            ensure_ascii=False,
        )
        tokens = await self.call(
            (": heartbeat\r\ndata: " + event + "\r\n\r\ndata: [DONE]\r\n\r\n").encode()
        )
        self.assertEqual(tokens, ["Tiếng Việt 👩🏽‍💻"])

    async def test_first_delta_does_not_wait_for_done_or_a_large_buffer(self):
        import asyncio

        class Live(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"choices":[{"delta":{"content":"first"}}]}\n\n'
                await asyncio.Event().wait()

        real = httpx.AsyncClient
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                200, headers={"content-type": "text/event-stream"}, stream=Live()
            )
        )
        settings = Settings(
            provider_url="http://127.0.0.1:8001/v1", provider_model="test"
        )
        with patch(
            "ceca_center.addons.ai_base.provider.httpx.AsyncClient",
            side_effect=lambda **kw: real(transport=transport, **kw),
        ):
            stream = Provider(settings).tokens([{"role": "user", "content": "Hello"}])
            self.assertEqual(await asyncio.wait_for(stream.__anext__(), 1), "first")
            await stream.aclose()

    async def test_missing_completion_marker_fails(self):
        with self.assertRaises(ServiceError) as error:
            await self.call(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')
        self.assertEqual(error.exception.code, "provider_stream_incomplete")

    async def test_error_frame_is_not_rendered_as_a_successful_answer(self):
        with self.assertRaises(ServiceError):
            await self.call(
                b'data: {"error":{"message":"private upstream detail"}}\n\ndata: [DONE]\n\n'
            )

    async def test_malformed_provider_shapes_fail_as_service_errors(self):
        for frame in [[], {"choices": [None]}, {"choices": "invalid"}]:
            with self.assertRaises(ServiceError):
                await self.call(("data: " + json.dumps(frame) + "\n\n").encode())

    async def test_http_and_content_type_fail_closed(self):
        for status, headers in [
            (401, None),
            (302, {"Location": "https://other.example"}),
            (200, {"Content-Type": "application/json"}),
        ]:
            with self.assertRaises(ServiceError):
                await self.call(b"{}", status, headers)

    async def test_invalid_json_and_empty_completion_fail(self):
        for body in [b"data: not-json\n\n", b"data: [DONE]\n\n"]:
            with self.assertRaises(ServiceError):
                await self.call(body)
