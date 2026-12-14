"""LangSmith tracing stays off unless both env vars are set. No network."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from iseloop.config import settings_for_tests
from iseloop.nebius_client import NebiusClient
from iseloop.pipeline import Outcome, _traced_handle_query, run_pipeline
from iseloop.tracing import maybe_wrap_openai, record_query_metadata, tracing_enabled

PROFILE = "Django, React, 1 year, Lagos"
_OFF = {"LANGSMITH_TRACING": "false", "LANGSMITH_API_KEY": ""}
_ON = {"LANGSMITH_TRACING": "true", "LANGSMITH_API_KEY": "test-langsmith-key"}


class _Message:
    content = '{"ok": true}'


class _Choice:
    message = _Message()


class _Usage:
    completion_tokens = 4
    prompt_tokens = 6


class _Response:
    choices = [_Choice()]
    usage = _Usage()
    model = "zai-org/GLM-5.3-Flash"


class _Completions:
    def __init__(self) -> None:
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        return _Response()


class _Chat:
    def __init__(self) -> None:
        self.completions = _Completions()


class _Client:
    def __init__(self) -> None:
        self.chat = _Chat()


class _Runner:
    def run(self, profile, score_only=False):
        return {
            "jobs": [],
            "runner": "local",
            "sandbox_id": None,
            "counts": {"remotive": 0},
            "fetched": 0,
            "skipped_unpaid": 0,
        }


class TracingGateTests(unittest.TestCase):
    def test_disabled_without_both_vars(self) -> None:
        cases = (
            {"LANGSMITH_TRACING": "false", "LANGSMITH_API_KEY": "test-langsmith-key"},
            {"LANGSMITH_TRACING": "true", "LANGSMITH_API_KEY": ""},
            {"LANGSMITH_TRACING": "", "LANGSMITH_API_KEY": ""},
        )
        for env in cases:
            with self.subTest(env=env):
                with mock.patch.dict(os.environ, env, clear=False):
                    self.assertFalse(tracing_enabled())

    def test_enabled_when_flag_and_key_are_set(self) -> None:
        with mock.patch.dict(os.environ, _ON, clear=False):
            self.assertTrue(tracing_enabled())

    def test_wrap_is_skipped_when_tracing_is_off(self) -> None:
        raw = _Client()
        with mock.patch.dict(os.environ, _OFF, clear=False):
            with mock.patch("langsmith.wrappers.wrap_openai") as wrap:
                self.assertIs(maybe_wrap_openai(raw), raw)
        wrap.assert_not_called()

    def test_wrap_openai_is_called_when_tracing_is_on(self) -> None:
        raw = _Client()
        wrapped = _Client()
        with mock.patch.dict(os.environ, _ON, clear=False):
            with mock.patch("langsmith.wrappers.wrap_openai", return_value=wrapped) as wrap:
                result = maybe_wrap_openai(raw)
        self.assertIs(result, wrapped)
        wrap.assert_called_once()
        self.assertIs(wrap.call_args.args[0], raw)
        self.assertEqual(wrap.call_args.kwargs.get("chat_name"), "Nebius Token Factory")

    def test_client_completes_with_tracing_disabled(self) -> None:
        raw = _Client()
        client = NebiusClient(settings_for_tests(nebius_api_key="test-nebius"))
        with mock.patch.dict(os.environ, _OFF, clear=False):
            with mock.patch("openai.OpenAI", return_value=raw):
                with mock.patch("langsmith.wrappers.wrap_openai") as wrap:
                    text, call = client.complete(system="sys", user="user", max_tokens=20, timeout=8)
        wrap.assert_not_called()
        self.assertEqual(text, '{"ok": true}')
        self.assertEqual(call.model, "zai-org/GLM-5.3-Flash")
        self.assertIsNotNone(call.completion_tokens)
        self.assertGreaterEqual(call.latency_s, 0)
        self.assertEqual(raw.chat.completions.calls, 1)

    def test_client_uses_the_wrapped_client_when_tracing_is_on(self) -> None:
        raw = _Client()
        wrapped = _Client()
        client = NebiusClient(settings_for_tests(nebius_api_key="test-nebius"))
        with mock.patch.dict(os.environ, _ON, clear=False):
            with mock.patch("openai.OpenAI", return_value=raw):
                with mock.patch("langsmith.wrappers.wrap_openai", return_value=wrapped):
                    text, call = client.complete(system="sys", user="user", max_tokens=20, timeout=8)
        self.assertEqual(text, '{"ok": true}')
        self.assertEqual(call.model, "zai-org/GLM-5.3-Flash")
        self.assertEqual(wrapped.chat.completions.calls, 1)
        self.assertEqual(raw.chat.completions.calls, 0)

    def test_parent_run_records_sandbox_and_feed_counts(self) -> None:
        class _Run:
            def __init__(self) -> None:
                self.metadata = None

            def add_metadata(self, metadata):
                self.metadata = metadata

        run = _Run()
        outcome = Outcome(
            kind="matches",
            match_meta={
                "sandbox_id": "sb_123",
                "counts": {"remotive": 2, "remoteok": 1},
                "fetched": 12,
                "skipped_unpaid": 1,
                "runner": "luxor",
            },
        )
        with mock.patch.dict(os.environ, _ON, clear=False):
            with mock.patch("langsmith.run_helpers.get_current_run_tree", return_value=run):
                record_query_metadata(outcome)
        self.assertEqual(run.metadata["sandbox_id"], "sb_123")
        self.assertEqual(run.metadata["job_feed_counts"], {"remotive": 2, "remoteok": 1})
        self.assertEqual(run.metadata["fetched"], 12)

    def test_pipeline_skips_the_parent_trace_when_tracing_is_off(self) -> None:
        with mock.patch.dict(os.environ, _OFF, clear=False):
            with mock.patch("iseloop.pipeline._traced_handle_query") as traced:
                outcome = run_pipeline(PROFILE, settings=settings_for_tests(), runner=_Runner())
        traced.assert_not_called()
        self.assertEqual(outcome.kind, "empty")
        self.assertEqual(outcome.match_meta["sandbox_id"], None)

    def test_pipeline_uses_the_parent_trace_when_tracing_is_on(self) -> None:
        canned = Outcome(kind="matches", match_meta={"sandbox_id": "sb_123", "counts": {"remotive": 4}})
        with mock.patch.dict(os.environ, _ON, clear=False):
            with mock.patch("iseloop.pipeline._traced_handle_query", return_value=canned) as traced:
                outcome = run_pipeline(PROFILE, settings=settings_for_tests(), runner=_Runner())
        traced.assert_called_once()
        self.assertEqual(traced.call_args.args[0], PROFILE)
        self.assertIs(outcome, canned)
        self.assertTrue(getattr(_traced_handle_query, "__langsmith_traceable__", False))


if __name__ == "__main__":
    unittest.main()
