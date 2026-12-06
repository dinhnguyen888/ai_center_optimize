"""Session-authenticated AI job submission and owner-scoped SSE relay.

SSE means server-sent events: the backend forwards incremental AI data while keeping
service credentials off the browser. Generator code uses captured primitives only,
not request-bound recordsets after the Odoo request environment has been released.
"""

import json

import requests
from odoo import http
from odoo.exceptions import AccessError
from odoo.http import request


class AIChatController(http.Controller):
    """Expose a narrow internal-user bridge without public service credentials."""

    @http.route(
        "/ai_intergration/chat/history", type="json", auth="user", methods=["POST"]
    )
    def history(self, channel_id):
        """Return the current user's persisted AI history for the canonical chat only."""
        if request.env["discuss.channel"].get_ai_chat() != int(channel_id):
            raise AccessError("The AI conversation is not accessible.")
        rows = request.env["ai.request"].search(
            [
                ("channel_id", "=", int(channel_id)),
                ("user_id", "=", request.env.uid),
                ("company_id", "=", request.env.company.id),
            ],
            order="create_date desc",
            limit=50,
        )
        return [
            {
                "id": row.id,
                "question": row.question,
                "answer": row.answer or "",
                "state": row.state,
                "source_message_id": row.source_message_id.id or False,
                "message_id": row.message_id.id or False,
            }
            for row in reversed(rows)
        ]

    @http.route("/ai_intergration/upload", type="http", auth="user", methods=["POST"])
    def upload(self, **kwargs):
        """Relay one bounded document with current-user credentials and normal CSRF.

        Uploaded bytes are forwarded only to the configured AI base URL, never a
        caller URL. The upload remains owned by this actor/company on AI service.
        """
        bridge = request.env["ai.service"]
        config = bridge._configuration()
        document = request.httprequest.files.get("file")
        if not document:
            return request.make_json_response({"error": "file_required"}, status=422)
        data = document.read(10000001)
        if len(data) > 10000000:
            return request.make_json_response({"error": "file_too_large"}, status=413)
        try:
            response = requests.post(
                config["url"].rstrip("/") + "/api/v1/uploads",
                headers=bridge._headers(config),
                data={"company_id": str(request.env.company.id)},
                files={"file": (document.filename, data, document.content_type)},
                timeout=(5, 30),
            )
            response.raise_for_status()
            return request.make_json_response(response.json(), status=201)
        except (requests.RequestException, ValueError):
            return request.make_json_response(
                {"error": "upload_unavailable"}, status=503
            )

    @http.route("/ai_intergration/chat", type="json", auth="user", methods=["POST"])
    def submit(
        self, question, channel_id, reference, kind="answer", ocr=False, upload_id=None
    ):
        """Queue a current-user request through the private model bridge."""
        return request.env["ai.request"]._submit(
            question, channel_id, reference, kind, ocr, upload_id
        )

    @http.route(
        "/ai_intergration/chat/<int:job_id>/status",
        type="json",
        auth="user",
        methods=["POST"],
    )
    def status(self, job_id):
        """Refresh only a record permitted by current owner/company rules."""
        return request.env["ai.request"].browse(job_id)._refresh()

    @http.route(
        "/ai_intergration/chat/<int:job_id>/events",
        type="http",
        auth="user",
        methods=["GET"],
    )
    def events(self, job_id):
        """Capture scoped upstream details then relay bounded SSE chunks unchanged.

        The stream carries no API key or actor proof. Opening it does not create a
        second inference job. The upstream service rechecks grants while streaming.
        """
        row = request.env["ai.request"].browse(job_id).exists()
        row.check_access("read")
        if (
            not row
            or row.user_id != request.env.user
            or row.company_id not in request.env.companies
        ):
            raise AccessError("AI request is not accessible.")
        bridge = request.env["ai.service"]
        config = bridge._configuration()
        headers = bridge._headers(config)
        url = (
            config["url"].rstrip("/")
            + "/api/v1/ai/requests/"
            + row.reference
            + "/events"
        )

        def generate():
            """Forward event bytes without buffering the whole answer; close on error."""
            try:
                with requests.get(
                    url, headers=headers, stream=True, timeout=(5, 60)
                ) as response:
                    response.raise_for_status()
                    for line in response.iter_lines(chunk_size=1):
                        yield line + b"\n"
            except requests.RequestException:
                yield b'event: failed\ndata: {"error":{"code":"ai_stream_unavailable"}}\n\n'

        return request.make_response(
            generate(),
            headers=[
                ("Content-Type", "text/event-stream"),
                ("Cache-Control", "no-cache"),
                ("X-Accel-Buffering", "no"),
            ],
        )
