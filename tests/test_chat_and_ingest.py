"""Chat acknowledgement order, the time guard, and the outside-user ping."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from uagents_core.contrib.protocols.chat import ChatMessage, TextContent

from iseloop.chat_flow import handle_chat_message
from iseloop.config import settings_for_tests
from iseloop.ingest import hashed_person_id, ping_unique_sender
from iseloop.pipeline import Outcome

ROOT = Path(__file__).resolve().parents[1]


class FakeContext:
    def __init__(self) -> None:
        self.sent = []

    async def send(self, sender: str, message) -> None:
        self.sent.append((sender, message))

    @property
    def logger(self):
        import logging

        return logging.getLogger("iseloop.test")


class ChatTests(unittest.TestCase):
    def test_acknowledgement_is_first_and_timeout_still_replies(self) -> None:
        ctx = FakeContext()
        message = ChatMessage(content=[TextContent(text="Django, React, 1 year, Lagos")])

        def slow(_text: str) -> Outcome:
            self.assertIsInstance(ctx.sent[0][1].acknowledged_msg_id, type(message.msg_id))
            time.sleep(0.4)
            return Outcome(kind="help")

        asyncio.run(
            handle_chat_message(
                ctx,
                "agent1qsender",
                message,
                pipeline=slow,
                sla_seconds=0.1,
                ping=None,
            )
        )
        self.assertEqual(ctx.sent[0][1].acknowledged_msg_id, message.msg_id)
        reply = ctx.sent[1][1].text()
        self.assertIn("time limit", reply)

    def test_empty_message_gets_the_example_prompt(self) -> None:
        ctx = FakeContext()
        message = ChatMessage(content=[TextContent(text="  ")])
        asyncio.run(
            handle_chat_message(
                ctx,
                "agent1qsender",
                message,
                pipeline=lambda _text: Outcome(kind="matches"),
                sla_seconds=2,
                ping=None,
            )
        )
        self.assertIn("Django, React, 1 year, Lagos", ctx.sent[1][1].text())


class IngestTests(unittest.TestCase):
    def test_noop_without_key(self) -> None:
        settings = settings_for_tests(ms_ingest_key="", data_dir=tempfile.mkdtemp())
        with mock.patch("iseloop.ingest.urllib.request.urlopen") as urlopen:
            sent = ping_unique_sender("agent1qperson", settings)
        self.assertFalse(sent)
        urlopen.assert_not_called()

    def test_posts_hash_once_and_hides_the_sender(self) -> None:
        settings = settings_for_tests(
            ms_ingest_key="test-ingest-key",
            ms_project_id="project-123",
            data_dir=tempfile.mkdtemp(),
        )
        sender = "agent1q" + "a" * 59
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"{}"

        def fake_urlopen(request, timeout=0):
            captured["url"] = request.full_url
            captured["header"] = request.get_header("X-ms-ingest-key")
            captured["body"] = request.data.decode()
            captured["timeout"] = timeout
            return FakeResponse()

        with mock.patch("iseloop.ingest.urllib.request.urlopen", fake_urlopen):
            first = ping_unique_sender(sender, settings)
            second = ping_unique_sender(sender, settings)

        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(captured["url"], settings.ms_ingest_url)
        self.assertEqual(captured["header"], "test-ingest-key")
        body = json.loads(captured["body"])
        self.assertEqual(body["channel"], "fetch")
        self.assertEqual(body["project_id"], "project-123")
        self.assertEqual(body["hashed_person_id"], hashed_person_id(sender, "test-ingest-key"))
        self.assertTrue(body["hashed_person_id"].startswith("u_"))
        self.assertEqual(len(body["hashed_person_id"]), 26)
        self.assertNotIn(sender, captured["body"])


class AddressTests(unittest.TestCase):
    def test_seed_prints_a_stable_agent_address_without_the_seed(self) -> None:
        env = os.environ.copy()
        env["AGENT_SEED"] = "test-seed-iseloop-not-a-secret"
        for name in (
            "NEBIUS_API_KEY",
            "NEBIUS_MODEL",
            "NEBIUS_MODEL_ID",
            "NEBIUS_BASE_URL",
            "LUXOR_API_KEY",
            "AGENT_HANDLE",
            "AGENTVERSE_API_KEY",
            "MS_INGEST_KEY",
        ):
            env.pop(name, None)
        outputs = []
        for _ in range(2):
            completed = subprocess.run(
                [sys.executable, "-m", "iseloop.register_stub"],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            outputs.append(completed.stdout)
            self.assertNotIn(env["AGENT_SEED"], completed.stdout)
            self.assertNotIn(env["AGENT_SEED"], completed.stderr)
        address_lines = [line for line in outputs[0].splitlines() if line.startswith("address: ")]
        self.assertEqual(len(address_lines), 1)
        address = address_lines[0].split("address: ", 1)[1]
        self.assertTrue(address.startswith("agent1q"))
        self.assertIn(address, outputs[1])
        self.assertIn("NEBIUS_BASE_URL: https://api.tokenfactory.nebius.com/v1/", outputs[0])
        self.assertIn("NEBIUS_MODEL: zai-org/GLM-5.3-Flash", outputs[0])


class HygieneTests(unittest.TestCase):
    def test_env_example_lists_keys_and_repo_has_no_live_secrets(self) -> None:
        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        for name in (
            "NEBIUS_API_KEY",
            "NEBIUS_MODEL",
            "NEBIUS_MODEL_ID",
            "NEBIUS_BASE_URL",
            "LUXOR_API_KEY",
            "AGENT_SEED",
            "AGENTVERSE_API_KEY",
            "MS_INGEST_KEY",
            "MS_PROJECT_ID",
            "ISELOOP_LOCAL_FALLBACK",
            "LANGSMITH_TRACING",
            "LANGSMITH_API_KEY",
            "LANGSMITH_PROJECT",
            "LANGSMITH_ENDPOINT",
        ):
            self.assertIn(name, example)
        self.assertNotIn("lx_", example)
        import re

        secret = re.compile(r"(?:lx_|tk_|sk-)[A-Za-z0-9]{8,}")
        for path in ROOT.rglob("*"):
            if not path.is_file():
                continue
            if any(part in {".git", ".venv", "__pycache__", "data"} for part in path.parts):
                continue
            if path.suffix in {".pyc", ".png", ".jpg"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            self.assertIsNone(secret.search(text), f"secret-like token in {path}")


if __name__ == "__main__":
    unittest.main()
