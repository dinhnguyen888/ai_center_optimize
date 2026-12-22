import json
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from deploy.webui import gateway


class WebUIBoundary(unittest.TestCase):
    def test_only_models_and_chat(self):
        with TestClient(gateway.app) as ui:
            self.assertEqual(ui.get("/v1/models").json()["data"][0]["id"], "ceca")
            for path in ("/api/v1/me", "/docs", "/openapi.json", "/v1/embeddings"):
                self.assertEqual(ui.get(path).status_code, 404)
            self.assertEqual(ui.post("/v1/models").status_code, 405)
            self.assertEqual(ui.post("/v1/chat/completions", json={}).status_code, 400)
            self.assertEqual(ui.post("/v1/chat/completions", content=b"x"*65537).status_code, 413)

    def test_fixed_route_identity_and_workspace(self):
        messages = [{"role": "user", "content": "日本語"}]
        def receive(req):
            self.assertEqual(str(req.url), "http://api:8000/api/v1/chat/completions")
            self.assertEqual(req.headers["authorization"], "Bearer dedicated")
            self.assertNotIn("cookie", req.headers)
            self.assertEqual(json.loads(req.content), {
                "messages": messages, "stream": True, "workspace_id": "private"})
            return httpx.Response(200, content=b"data: [DONE]\n\n")

        client = httpx.AsyncClient(transport=httpx.MockTransport(receive))
        with TestClient(gateway.app) as ui, patch.dict("os.environ", CECA_WORKSPACE="private"), \
                patch.object(gateway.Path, "read_text", return_value="dedicated"), \
                patch.object(httpx, "AsyncClient", return_value=client):
            response = ui.post("/v1/chat/completions", json={
                "model": "ceca", "stream": True, "messages": messages,
                "workspace_id": "other", "rag": True, "conversation_id": "other"},
                headers={"Authorization": "Bearer user", "Cookie": "session=test"})
            self.assertEqual(response.text, "data: [DONE]\n\n")
