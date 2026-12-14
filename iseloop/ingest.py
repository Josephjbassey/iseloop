"""Outside-user ping for Merry Shipmas.

REPLACE `_post_ingest` if the official fetch_users_ping.py snippet differs.
The body below follows the Fetch.ai challenge requirement: hash the sender
locally with HMAC-SHA256, then POST project_id, channel "fetch", and
hashed_person_id (u_ plus 24 hex characters) to the public users endpoint
with header X-MS-Ingest-Key.

This function is a no-op when MS_INGEST_KEY is unset. Raw sender addresses
are never sent or written to the dedupe file.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import urllib.request
from pathlib import Path

from iseloop.config import Settings, load_settings

log = logging.getLogger("iseloop.ingest")
_lock = threading.Lock()
_memory: set[str] = set()
_warned = False


def hashed_person_id(sender: str, key: str) -> str:
    digest = hmac.new(key.encode("utf-8"), sender.encode("utf-8"), hashlib.sha256).hexdigest()
    return "u_" + digest[:24]


def ping_unique_sender(sender: str, settings: Settings | None = None) -> bool:
    """Ping once per unique sender. Returns True only when a request was sent."""
    settings = settings or load_settings()
    if not settings.ms_ingest_key:
        return False
    if not sender:
        return False
    if not settings.ms_project_id:
        _warn_once("MS_INGEST_KEY is set and MS_PROJECT_ID is empty, so the user ping was skipped.")
        return False

    person = hashed_person_id(sender, settings.ms_ingest_key)
    with _lock:
        seen = _load_seen(settings)
        if person in seen or person in _memory:
            return False
        _memory.add(person)
    try:
        _post_ingest(settings, person)
    except Exception:
        log.warning("outside-user ping failed", exc_info=True)
        with _lock:
            _memory.discard(person)
        return False
    with _lock:
        seen.add(person)
        _save_seen(settings, seen)
    return True


def _post_ingest(settings: Settings, person: str) -> None:
    # REPLACE this request if the official snippet uses different field names.
    body = json.dumps(
        {
            "project_id": settings.ms_project_id,
            "channel": "fetch",
            "hashed_person_id": person,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        settings.ms_ingest_url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-MS-Ingest-Key": settings.ms_ingest_key,
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=3) as response:
        response.read()


def _seen_path(settings: Settings) -> Path:
    return Path(settings.data_dir) / "pinged_ids.json"


def _load_seen(settings: Settings) -> set[str]:
    path = _seen_path(settings)
    if not path.is_file():
        return set()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if not isinstance(payload, list):
        return set()
    return {str(item) for item in payload}


def _save_seen(settings: Settings, seen: set[str]) -> None:
    path = _seen_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(seen)), encoding="utf-8")


def _warn_once(message: str) -> None:
    global _warned
    if _warned:
        return
    _warned = True
    log.warning(message)
