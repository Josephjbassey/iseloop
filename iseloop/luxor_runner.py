"""Run job fetch and fit scoring inside a Luxor Sandbox, with a local fallback.

The default agent path calls luxor_ai.Sandbox.create and execs match_task.py
in the guest. ISELOOP_LOCAL_FALLBACK=1 runs the same function on this machine
for development and the offline test. Local results never invent a sandbox id.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from iseloop.config import Settings
from iseloop.match_task import run_match

log = logging.getLogger("iseloop.luxor")

SCRIPT_NAME = "iseloop_match_task.py"
PROFILE_NAME = "profile.json"
JSON_START = "ISELOOP_JSON_START"
JSON_END = "ISELOOP_JSON_END"


class LuxorConfigError(RuntimeError):
    """Raised when the sandbox path is selected and LUXOR_API_KEY is missing."""


class LocalMatchRunner:
    """Development runner. Same scoring code, no Luxor session."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def run(self, profile: dict, *, score_only: bool = False) -> dict:
        import time

        started = time.perf_counter()
        result = run_match(
            profile,
            cache_path=str(Path(self.settings.data_dir) / "jobs_cache.json"),
            ttl_seconds=self.settings.job_cache_ttl_seconds,
            fixture=self.settings.job_fixture or None,
            score_only=score_only,
        )
        result["runner"] = "local"
        result["sandbox_id"] = None
        result["sandbox_seconds"] = round(time.perf_counter() - started, 3)
        result["network_mode"] = ""
        result["network_restriction_reason"] = ""
        return result

    def warmup(self) -> None:
        return None

    def close(self) -> None:
        return None


class LuxorMatchRunner:
    """Keep one short-lived sandbox and reuse it across chats in this process."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = threading.Lock()
        self._sandbox = None

    def run(self, profile: dict, *, score_only: bool = False) -> dict:
        import time

        if not self.settings.luxor_api_key:
            raise LuxorConfigError(
                "LUXOR_API_KEY is unset. Add a Luxor key, or set ISELOOP_LOCAL_FALLBACK=1 "
                "to score on this machine during development."
            )
        last_error: Exception | None = None
        for _attempt in (1, 2):
            with self._lock:
                try:
                    sandbox = self._ensure()
                    started = time.perf_counter()
                    payload = _exec(sandbox, profile, self.settings, score_only=score_only)
                    payload["runner"] = "luxor"
                    payload["sandbox_id"] = sandbox.id
                    payload["sandbox_seconds"] = round(time.perf_counter() - started, 3)
                    payload["network_mode"] = str(getattr(sandbox, "network_mode", "") or "")
                    payload["network_restriction_reason"] = str(
                        getattr(sandbox, "network_restriction_reason", "") or ""
                    )
                    log.info(
                        "luxor sandbox %s finished in %.3fs network_mode=%s",
                        sandbox.id,
                        payload["sandbox_seconds"],
                        payload["network_mode"],
                    )
                    return payload
                except Exception as exc:  # noqa: BLE001 - drop a dead session and retry once
                    last_error = exc
                    log.warning("luxor task failed (%s); closing the session", type(exc).__name__)
                    self._close()
        assert last_error is not None
        raise last_error

    def warmup(self) -> None:
        with self._lock:
            self._ensure()

    def close(self) -> None:
        with self._lock:
            self._close()

    def _ensure(self):
        if self._sandbox is not None:
            return self._sandbox
        from luxor_ai import Sandbox

        kwargs = {
            "name": "iseloop-match",
            "cpu_cores": 1,
            "memory_mb": 512,
            "max_duration": self.settings.sandbox_max_duration,
            "metadata": {"app": "iseloop"},
            "timeout": self.settings.sandbox_create_timeout,
        }
        if self.settings.luxor_api_key:
            kwargs["api_key"] = self.settings.luxor_api_key
        if self.settings.luxor_api_url:
            kwargs["base_url"] = self.settings.luxor_api_url
        log.info("creating luxor sandbox iseloop-match")
        self._sandbox = Sandbox.create(**kwargs)
        log.info("luxor sandbox ready id=%s", self._sandbox.id)
        return self._sandbox

    def _close(self) -> None:
        sandbox = self._sandbox
        self._sandbox = None
        if sandbox is None:
            return
        try:
            sandbox.close()
        except Exception:  # noqa: BLE001 - shutdown must not hide the original error
            log.warning("failed to terminate luxor sandbox", exc_info=True)


def make_runner(settings: Settings) -> LocalMatchRunner | LuxorMatchRunner:
    if settings.local_fallback:
        return LocalMatchRunner(settings)
    if not settings.luxor_api_key:
        raise LuxorConfigError(
            "LUXOR_API_KEY is unset. Add a Luxor key, or set ISELOOP_LOCAL_FALLBACK=1 "
            "to score on this machine during development."
        )
    return LuxorMatchRunner(settings)


def _exec(sandbox, profile: dict, settings: Settings, *, score_only: bool) -> dict:
    script = Path(__file__).with_name("match_task.py").read_text(encoding="utf-8")
    sandbox.fs.write_text(SCRIPT_NAME, script)
    sandbox.fs.write_text(PROFILE_NAME, json.dumps(profile))
    argv = ["python3", SCRIPT_NAME, PROFILE_NAME]
    if score_only:
        argv.append("--score-only")
    result = sandbox.exec(
        *argv,
        timeout=settings.sandbox_exec_timeout,
        env={
            "JOB_CACHE_TTL_SECONDS": str(settings.job_cache_ttl_seconds),
            "ISELOOP_CACHE": "iseloop_jobs_cache.json",
        },
    )
    timed_out = bool(getattr(result, "timed_out", False))
    exit_code = getattr(result, "exit_code", 1)
    ok = getattr(result, "ok", exit_code == 0) and not timed_out
    if not ok:
        stderr = (getattr(result, "stderr_text", "") or "")[-400:]
        reason = "timed out" if timed_out else f"exit {exit_code}"
        raise RuntimeError(f"sandbox task {reason}: {stderr}")
    return _parse_stdout(getattr(result, "stdout_text", "") or "")


def _parse_stdout(stdout: str) -> dict:
    if JSON_START in stdout and JSON_END in stdout:
        raw = stdout.split(JSON_START, 1)[1].split(JSON_END, 1)[0]
    else:
        raw = stdout
    payload = json.loads(raw.strip())
    if not isinstance(payload, dict):
        raise RuntimeError("sandbox task returned a non-object")
    return payload
