"""Optional LangSmith traces for Nebius Token Factory calls.

Tracing is on only when LANGSMITH_TRACING is true and LANGSMITH_API_KEY is
set. Otherwise this module does not wrap the client and does not contact
LangSmith. When tracing is on, the SDK batches uploads in the background, so
a chat reply is not held for the trace post.
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger("iseloop.tracing")

_TRUE = {"1", "true", "yes", "on"}


def tracing_enabled() -> bool:
    """True only when both the flag and an API key are present."""
    flag = (os.environ.get("LANGSMITH_TRACING") or "").strip().lower()
    key = (os.environ.get("LANGSMITH_API_KEY") or "").strip()
    return flag in _TRUE and bool(key)


def activate_tracing_env() -> None:
    """Make the SDK actually emit traces, without overriding a chosen project.

    LangSmith sends runs only when LANGSMITH_TRACING is the string ``true``.
    Call this after :func:`tracing_enabled` has already passed.
    """
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ.setdefault("LANGSMITH_PROJECT", "iseloop")
    try:
        from langsmith.utils import get_env_var

        get_env_var.cache_clear()
    except Exception:
        log.debug("could not refresh LangSmith env cache", exc_info=True)


def maybe_wrap_openai(client):
    """Return a LangSmith-wrapped client, or the original client when tracing is off.

    A wrap failure returns the original client so a tracing problem cannot
    block the ASI:One reply.
    """
    if not tracing_enabled():
        return client
    try:
        activate_tracing_env()
        from langsmith.wrappers import wrap_openai

        return wrap_openai(client, chat_name="Nebius Token Factory")
    except Exception:
        log.warning("LangSmith wrap failed; Nebius calls continue without tracing", exc_info=True)
        return client


def record_query_metadata(outcome) -> None:
    """Attach the sandbox id and feed counts to the current parent run."""
    if not tracing_enabled():
        return
    try:
        from langsmith.run_helpers import get_current_run_tree

        run = get_current_run_tree()
        if run is None:
            return
        meta = getattr(outcome, "match_meta", None) or {}
        if not isinstance(meta, dict):
            meta = {}
        counts = meta.get("counts") or {}
        if not isinstance(counts, dict):
            counts = {}
        run.add_metadata(
            {
                "sandbox_id": meta.get("sandbox_id"),
                "job_feed_counts": counts,
                "fetched": meta.get("fetched"),
                "skipped_unpaid": meta.get("skipped_unpaid"),
                "runner": meta.get("runner"),
            }
        )
    except Exception:
        log.warning("LangSmith metadata update failed", exc_info=True)
