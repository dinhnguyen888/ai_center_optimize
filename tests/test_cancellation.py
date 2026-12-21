import asyncio
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from ceca_center.main import create_app
from pg_fixture import isolated_database
from ceca_center.settings import Settings


class CancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_closing_a_live_graph_releases_its_durable_lease(self):
        with tempfile.TemporaryDirectory() as path:
            settings = Settings(
                database_url=isolated_database(self),
                data_dir=Path(path),
                registry=Path(path) / "missing.json",
                worker_enabled=False,
            )
            closed = asyncio.Event()

            class Provider:
                async def tokens(self, messages):
                    try:
                        yield "first"
                        await asyncio.Event().wait()
                    finally:
                        closed.set()

            app = create_app(settings, provider=Provider())
            token = app.state.registry.google_login(
                {
                    "sub": "cancel",
                    "email": "cancel@example.test",
                    "email_verified": True,
                }
            )
            ctx = app.state.registry.authenticate("Bearer " + token)
            conversation = app.state.conversations.create(ctx, "default")
            turn = app.state.conversations.begin(
                ctx, conversation["id"], str(uuid4()), "hello"
            )
            stream = app.state.chat_graph.events(
                {
                    "ctx": ctx,
                    "turn": turn,
                    "workspace": "default",
                    "question": "hello",
                    "use_rag": False,
                }
            )
            self.assertEqual((await stream.__anext__())["event"], "sources")
            self.assertEqual((await stream.__anext__())["event"], "delta")
            await stream.aclose()
            await asyncio.wait_for(closed.wait(), 2)
            with app.state.store.connect() as db:
                self.assertIsNone(
                    db.execute("SELECT active_run FROM conversations").fetchone()[0]
                )
                self.assertEqual(
                    db.execute("SELECT state FROM chat_turns").fetchone()[0], "failed"
                )
