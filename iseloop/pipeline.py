"""Match a chat message to paid jobs, then ask Nebius for reasons and a pitch.

Job fetch and scoring run in the Luxor runner (sandbox by default). Parsing,
reasons, and the pitch go through Nebius when NEBIUS_API_KEY is set. Parse
runs at the same time as the first score so the reply can land inside the
15 second guard.
"""

from __future__ import annotations

import contextvars
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from langsmith import traceable

from iseloop.config import Settings, load_settings
from iseloop.luxor_runner import LuxorConfigError, make_runner
from iseloop.nebius_client import NebiusCall, NebiusClient
from iseloop.profile import has_search_signal, normalize_profile, parse_profile, profiles_differ
from iseloop.tracing import record_query_metadata, tracing_enabled

log = logging.getLogger("iseloop.pipeline")

_runner = None
_runner_lock_settings_id: tuple | None = None


@dataclass
class Outcome:
    kind: str
    profile: dict | None = None
    jobs: list = field(default_factory=list)
    reasons: list = field(default_factory=list)
    pitch: str = ""
    pitch_source: str = ""
    calls: list[NebiusCall] = field(default_factory=list)
    match_meta: dict = field(default_factory=dict)
    error: str = ""


def run_pipeline(
    text: str,
    *,
    settings: Settings | None = None,
    runner=None,
    nebius: NebiusClient | None = None,
) -> Outcome:
    settings = settings or load_settings()
    hint = parse_profile(text)
    if not has_search_signal(hint):
        return Outcome(kind="help", profile=hint)

    if runner is None:
        try:
            runner = default_runner(settings)
        except LuxorConfigError as exc:
            return Outcome(kind="error", profile=hint, error=str(exc))

    client = nebius
    if client is None and settings.nebius_api_key:
        client = NebiusClient(settings)

    if tracing_enabled():
        from iseloop.tracing import activate_tracing_env

        activate_tracing_env()
        return _traced_handle_query(text, settings=settings, runner=runner, nebius=client, hint=hint)
    return _execute_pipeline(text, settings=settings, runner=runner, nebius=client, hint=hint)


def _trace_inputs(inputs: dict) -> dict:
    text = inputs.get("text") or ""
    return {"text": text if isinstance(text, str) else ""}


def _trace_outputs(outcome: object) -> dict:
    meta = getattr(outcome, "match_meta", None) or {}
    if not isinstance(meta, dict):
        meta = {}
    counts = meta.get("counts") or {}
    jobs = getattr(outcome, "jobs", None) or []
    return {
        "kind": getattr(outcome, "kind", ""),
        "pitch_source": getattr(outcome, "pitch_source", ""),
        "job_count": len(jobs),
        "sandbox_id": meta.get("sandbox_id"),
        "job_feed_counts": counts if isinstance(counts, dict) else {},
    }


@traceable(name="iseloop.handle_query", process_inputs=_trace_inputs, process_outputs=_trace_outputs)
def _traced_handle_query(
    text: str,
    *,
    settings: Settings,
    runner,
    nebius: NebiusClient | None,
    hint: dict,
) -> Outcome:
    outcome = _execute_pipeline(text, settings=settings, runner=runner, nebius=nebius, hint=hint)
    record_query_metadata(outcome)
    return outcome


def _execute_pipeline(
    text: str,
    *,
    settings: Settings,
    runner,
    nebius: NebiusClient | None,
    hint: dict,
) -> Outcome:
    client = nebius
    calls: list[NebiusCall] = []
    profile = hint
    try:
        # Copy the tracing context so a Nebius parse started in this pool
        # stays a child of iseloop.handle_query. Harmless when tracing is off.
        ctx = contextvars.copy_context()
        with ThreadPoolExecutor(max_workers=2) as pool:
            match_future = pool.submit(ctx.run, runner.run, hint)
            parse_future = pool.submit(ctx.run, _safe_parse, client, text) if client is not None else None
            if parse_future is not None:
                try:
                    parsed, call = parse_future.result(timeout=min(5, settings.llm_timeout_seconds + 1))
                except TimeoutError:
                    log.warning("nebius parse exceeded its wait; scoring continues with the local parse")
                    parsed, call = None, None
                if call is not None:
                    calls.append(call)
                if parsed:
                    profile = normalize_profile(parsed, hint)
            matched = match_future.result(
                timeout=settings.sandbox_create_timeout + settings.sandbox_exec_timeout + 2
            )
    except LuxorConfigError as exc:
        return Outcome(kind="error", profile=hint, error=str(exc), calls=calls)
    except Exception:
        log.exception("match failed")
        return Outcome(
            kind="error",
            profile=profile,
            error="The job search failed before scoring finished.",
            calls=calls,
        )

    if profiles_differ(profile, hint):
        try:
            matched = runner.run(profile, score_only=True)
        except Exception:
            log.warning("rescore failed; keeping the first ranking", exc_info=True)

    jobs = list(matched.get("jobs") or [])
    if not jobs:
        return Outcome(
            kind="empty",
            profile=profile,
            calls=calls,
            match_meta=_meta(matched),
        )

    reasons: list[str] = []
    pitch = ""
    pitch_source = "template"
    if client is not None:
        try:
            reasons, pitch, call = client.write_pitch(profile, jobs)
            calls.append(call)
            if pitch:
                pitch_source = "nebius"
        except Exception:
            log.warning("nebius pitch failed; using the template", exc_info=True)

    from iseloop.reply import template_pitch, template_reason

    reasons = [
        reasons[index] if index < len(reasons) and reasons[index] else template_reason(profile, job)
        for index, job in enumerate(jobs)
    ]
    if not pitch:
        pitch = template_pitch(profile, jobs[0])
        pitch_source = "template"
    return Outcome(
        kind="matches",
        profile=profile,
        jobs=jobs,
        reasons=reasons,
        pitch=pitch,
        pitch_source=pitch_source,
        calls=calls,
        match_meta=_meta(matched),
    )


def default_runner(settings: Settings):
    global _runner, _runner_lock_settings_id
    key = (
        settings.local_fallback,
        bool(settings.luxor_api_key),
        settings.job_fixture,
        settings.data_dir,
    )
    if _runner is None or _runner_lock_settings_id != key:
        if _runner is not None:
            _runner.close()
        _runner = make_runner(settings)
        _runner_lock_settings_id = key
    return _runner


def close_default_runner() -> None:
    global _runner, _runner_lock_settings_id
    if _runner is not None:
        _runner.close()
    _runner = None
    _runner_lock_settings_id = None


def _safe_parse(client: NebiusClient, text: str) -> tuple[dict | None, NebiusCall | None]:
    try:
        return client.parse_profile(text)
    except Exception:
        log.warning("nebius parse failed; using the local profile parse", exc_info=True)
        return None, None


def _meta(matched: dict) -> dict:
    return {
        "runner": matched.get("runner"),
        "sandbox_id": matched.get("sandbox_id"),
        "sandbox_seconds": matched.get("sandbox_seconds"),
        "network_mode": matched.get("network_mode") or "",
        "network_restriction_reason": matched.get("network_restriction_reason") or "",
        "fetched": matched.get("fetched"),
        "considered": matched.get("considered"),
        "skipped_unpaid": matched.get("skipped_unpaid"),
        "counts": matched.get("counts") or {},
        "errors": matched.get("errors") or [],
        "cached": matched.get("cached"),
    }
