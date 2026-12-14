"""Offline checks for parsing, scoring, the pitch pipeline, and the CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from iseloop.cli import bundled_fixture
from iseloop.config import NEBIUS_DEFAULT_BASE_URL, NEBIUS_DEFAULT_MODEL, settings_for_tests
from iseloop.luxor_runner import LuxorMatchRunner, _parse_stdout
from iseloop.match_task import score_jobs
from iseloop.nebius_client import NebiusCall, format_badge, format_telemetry_json
from iseloop.pipeline import Outcome, run_pipeline
from iseloop.profile import parse_profile
from iseloop.reply import render

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "Django, React, 1 year, Lagos"


class ParseTests(unittest.TestCase):
    def test_example_message(self) -> None:
        profile = parse_profile(PROFILE)
        self.assertEqual([item.lower() for item in profile["skills"]], ["django", "react"])
        self.assertEqual(profile["years"], 1)
        self.assertEqual(profile["location"].lower(), "lagos")
        self.assertEqual(profile["level"], "junior")


class ScoreTests(unittest.TestCase):
    def test_fixture_ranks_the_junior_role_and_skips_unpaid(self) -> None:
        jobs = json.loads(bundled_fixture().read_text(encoding="utf-8"))["jobs"]
        ranked, skipped = score_jobs(parse_profile(PROFILE), jobs)
        titles = [job["title"] for job in ranked[:3]]
        self.assertEqual(titles[0], "Junior Django and React Developer")
        self.assertNotIn("Unpaid Software Internship", titles)
        self.assertNotIn("Staff Rust Engineer", titles)
        self.assertGreaterEqual(skipped, 1)
        self.assertGreater(ranked[0]["score"], ranked[1]["score"])
        self.assertLessEqual(ranked[0]["score"], 100)

    def test_a_description_mention_does_not_outrank_a_tagged_role(self) -> None:
        jobs = [
            {
                "id": "a",
                "title": "Partnerships Manager",
                "company": "Deblock",
                "url": "https://example.com/jobs/partnerships",
                "location": "Remote",
                "remote": True,
                "tags": ["sales"],
                "description": "The team uses React for an internal dashboard and will lead the rollout.",
                "source": "Remote OK",
                "paid": True,
            },
            {
                "id": "b",
                "title": "Full-Stack Developer",
                "company": "Fluence",
                "url": "https://example.com/jobs/fullstack",
                "location": "Worldwide",
                "remote": True,
                "tags": ["react", "javascript"],
                "description": "You will lead a feature. Paid role.",
                "source": "Remotive",
                "paid": True,
            },
        ]
        ranked, _skipped = score_jobs(parse_profile(PROFILE), jobs)
        titles = [job["title"] for job in ranked]
        self.assertEqual(titles[0], "Full-Stack Developer")
        self.assertNotIn("Partnerships Manager", titles)
        self.assertFalse(ranked[0]["reason_facts"]["senior"])

    def test_unpaid_internship_text_is_excluded(self) -> None:
        from iseloop.match_task import _is_paid

        self.assertFalse(_is_paid("Software Internship", "This internship is unpaid.", "", ""))
        self.assertTrue(_is_paid("Junior Developer", "Paid role.", "full_time", "$40k"))

    def test_script_entrypoint_prints_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            profile_path = Path(tmp) / "profile.json"
            profile_path.write_text(json.dumps(parse_profile(PROFILE)), encoding="utf-8")
            env = os.environ.copy()
            env["ISELOOP_JOB_FIXTURE"] = str(bundled_fixture())
            completed = subprocess.run(
                [sys.executable, "-m", "iseloop.match_task", str(profile_path)],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = _parse_stdout(completed.stdout)
        self.assertEqual(payload["jobs"][0]["company"], "Palm Circuit")


class PipelineTests(unittest.TestCase):
    def test_greeting_does_not_search(self) -> None:
        outcome = run_pipeline("hello", settings=settings_for_tests())
        self.assertEqual(outcome.kind, "help")

    def test_offline_pipeline_has_pitch_and_does_not_fake_nebius(self) -> None:
        settings = settings_for_tests(
            local_fallback=True,
            job_fixture=str(bundled_fixture()),
            data_dir=tempfile.mkdtemp(),
        )
        outcome = run_pipeline(PROFILE, settings=settings)
        text = render(outcome)
        self.assertEqual(outcome.kind, "matches")
        self.assertEqual(len(outcome.jobs), 3)
        self.assertIn("Palm Circuit", outcome.pitch)
        self.assertIn("Fit", text)
        self.assertIn("offline template", text)
        self.assertNotIn("Generated by", text)
        self.assertIsNone(format_telemetry_json([]))
        self.assertIsNone(outcome.match_meta["sandbox_id"])
        self.assertEqual(outcome.match_meta["runner"], "local")
        self.assertNotIn("Unpaid Software Internship", text)

    def test_reply_shows_measured_nebius_and_sandbox_lines(self) -> None:
        outcome = Outcome(
            kind="matches",
            profile={"skills": ["django"], "years": 1, "location": "Lagos", "level": "junior"},
            jobs=[
                {
                    "title": "Junior Django Developer",
                    "company": "Palm Circuit",
                    "url": "https://example.com/jobs/palm",
                    "score": 80,
                    "source": "Remotive",
                    "remote": True,
                    "location": "Remote",
                    "reason_facts": {"skill_hits": ["django"], "senior": False},
                }
            ],
            reasons=["Uses Django and is remote."],
            pitch="Hello Palm Circuit team, I am applying.",
            pitch_source="nebius",
            calls=[
                NebiusCall(
                    model="zai-org/GLM-5.3-Flash",
                    latency_s=1.2,
                    completion_tokens=20,
                    prompt_tokens=5,
                )
            ],
            match_meta={
                "runner": "luxor",
                "sandbox_id": "sb_example",
                "sandbox_seconds": 2.1,
                "network_mode": "FULL",
                "fetched": 4,
                "skipped_unpaid": 1,
                "counts": {"remoteok": 4},
            },
        )
        text = render(outcome)
        self.assertIn("Generated by zai-org/GLM-5.3-Flash on Nebius in 1.2s", text)
        self.assertIn("Luxor sandbox sb_example ran job fetch and fit scoring in 2.1s", text)
        self.assertNotIn("offline template", text)

    def test_badge_uses_measured_call_data(self) -> None:
        calls = [
            NebiusCall(model=NEBIUS_DEFAULT_MODEL, latency_s=1.84, completion_tokens=42, prompt_tokens=10)
        ]
        badge = format_badge(calls)
        proof = format_telemetry_json(calls)
        self.assertIn("Generated by zai-org/GLM-5.3-Flash on Nebius in 1.8s", badge)
        self.assertEqual(proof["latencyMs"], 1840)
        self.assertEqual(proof["tokensPerSec"], round(42 / 1.84, 1))
        self.assertIn(NEBIUS_DEFAULT_BASE_URL, NEBIUS_DEFAULT_BASE_URL)
        missing = format_telemetry_json(
            [NebiusCall(model="zai-org/GLM-5.3-Flash", latency_s=1.0, completion_tokens=None, prompt_tokens=None)]
        )
        self.assertIsNone(missing["tokensPerSec"])


class LuxorWiringTests(unittest.TestCase):
    def test_runner_records_sandbox_id_from_exec_output(self) -> None:
        class FakeFS:
            def __init__(self) -> None:
                self.files: dict[str, str] = {}

            def write_text(self, path: str, text: str) -> None:
                self.files[path] = text

        class FakeResult:
            stdout_text = ""
            stderr_text = ""
            exit_code = 0
            ok = True
            timed_out = False

            def __init__(self, stdout: str) -> None:
                self.stdout_text = stdout

        class FakeSandbox:
            id = "sb_test_123"
            network_mode = "FULL"
            network_restriction_reason = ""

            def __init__(self) -> None:
                self.fs = FakeFS()

            def exec(self, *argv, **kwargs):
                self.argv = argv
                self.kwargs = kwargs
                script = self.fs.files["iseloop_match_task.py"]
                self.script = script
                payload = {
                    "jobs": [
                        {
                            "title": "Junior Django and React Developer",
                            "company": "Palm Circuit",
                            "url": "https://example.com/jobs/palm-circuit-junior",
                            "score": 90,
                            "source": "Remotive",
                            "remote": True,
                            "location": "Remote",
                            "reason_facts": {"skill_hits": ["django"], "senior": False},
                        }
                    ],
                    "fetched": 1,
                    "considered": 1,
                    "skipped_unpaid": 0,
                    "counts": {"fixture": 1},
                    "errors": [],
                }
                return FakeResult(
                    "ISELOOP_JSON_START\n" + json.dumps(payload) + "\nISELOOP_JSON_END\n"
                )

            def close(self) -> None:
                return None

        settings = settings_for_tests(local_fallback=False, luxor_api_key="test-luxor-key")
        runner = LuxorMatchRunner(settings)
        fake = FakeSandbox()
        runner._sandbox = fake
        result = runner.run(parse_profile(PROFILE))
        self.assertEqual(result["sandbox_id"], "sb_test_123")
        self.assertEqual(result["runner"], "luxor")
        self.assertIn("def run_match", fake.script)
        self.assertNotIn("LUXOR_API_KEY", fake.kwargs.get("env", {}))
        self.assertNotIn("NEBIUS_API_KEY", fake.kwargs.get("env", {}))
        self.assertIn("python3", fake.argv)


class CliTests(unittest.TestCase):
    def test_offline_command(self) -> None:
        env = os.environ.copy()
        env.pop("LANGSMITH_TRACING", None)
        env.pop("LANGSMITH_API_KEY", None)
        completed = subprocess.run(
            [sys.executable, "-m", "iseloop.cli", "--offline", PROFILE],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
            env=env,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("Junior Django and React Developer", completed.stdout)
        self.assertIn("ready to send", completed.stdout)
        self.assertIn("Local fallback", completed.stdout)
        self.assertNotIn("Generated by", completed.stdout)


if __name__ == "__main__":
    unittest.main()
