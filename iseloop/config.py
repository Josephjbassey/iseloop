"""Environment settings. Secrets stay in the process environment and are never logged."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Official Nebius Token Factory OpenAI-compatible base.
# https://docs.tokenfactory.nebius.com/api-reference/introduction
NEBIUS_DEFAULT_BASE_URL = "https://api.tokenfactory.nebius.com/v1/"
NEBIUS_DEFAULT_MODEL = "zai-org/GLM-5.3-Flash"

# Fetch.ai challenge book: hashed outside-user counter.
MS_INGEST_DEFAULT_URL = "https://app.merryshipmas.com/api/v1/public/users"


def _flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def load_env() -> None:
    """Load ./.env without overriding variables already set, and without walking parent directories."""
    load_dotenv(Path.cwd() / ".env", override=False)


def nebius_model() -> str:
    """Prefer NEBIUS_MODEL_ID (hackathon checker), then NEBIUS_MODEL, then the default."""
    return (
        os.environ.get("NEBIUS_MODEL_ID")
        or os.environ.get("NEBIUS_MODEL")
        or NEBIUS_DEFAULT_MODEL
    ).strip()


def nebius_base_url() -> str:
    raw = (os.environ.get("NEBIUS_BASE_URL") or NEBIUS_DEFAULT_BASE_URL).strip()
    return raw if raw.endswith("/") else raw + "/"


@dataclass
class Settings:
    nebius_api_key: str
    nebius_model: str
    nebius_base_url: str
    luxor_api_key: str
    luxor_api_url: str
    local_fallback: bool
    job_fixture: str
    agent_seed: str
    agent_name: str
    agent_handle: str
    agent_port: int
    agentverse_api_key: str
    agent_endpoint: str
    ms_ingest_key: str
    ms_project_id: str
    ms_ingest_url: str
    llm_timeout_seconds: int
    agent_sla_seconds: int
    job_cache_ttl_seconds: int
    sandbox_exec_timeout: int
    sandbox_create_timeout: int
    sandbox_max_duration: int
    data_dir: str

    def __repr__(self) -> str:
        return (
            "Settings("
            f"model={self.nebius_model!r}, "
            f"local_fallback={self.local_fallback}, "
            f"nebius_key_set={bool(self.nebius_api_key)}, "
            f"luxor_key_set={bool(self.luxor_api_key)}, "
            f"ingest_key_set={bool(self.ms_ingest_key)}"
            ")"
        )


def settings_for_tests(**overrides: object) -> Settings:
    """Build settings without reading the process environment. For unit tests."""
    base = Settings(
        nebius_api_key="",
        nebius_model=NEBIUS_DEFAULT_MODEL,
        nebius_base_url=NEBIUS_DEFAULT_BASE_URL,
        luxor_api_key="",
        luxor_api_url="",
        local_fallback=True,
        job_fixture="",
        agent_seed="",
        agent_name="iseloop",
        agent_handle="",
        agent_port=8000,
        agentverse_api_key="",
        agent_endpoint="",
        ms_ingest_key="",
        ms_project_id="",
        ms_ingest_url=MS_INGEST_DEFAULT_URL,
        llm_timeout_seconds=8,
        agent_sla_seconds=15,
        job_cache_ttl_seconds=600,
        sandbox_exec_timeout=8,
        sandbox_create_timeout=12,
        sandbox_max_duration=600,
        data_dir="data",
    )
    for key, value in overrides.items():
        setattr(base, key, value)
    return base


def load_settings() -> Settings:
    load_env()
    port = os.environ.get("PORT") or os.environ.get("AGENT_PORT") or "8000"
    return Settings(
        nebius_api_key=(os.environ.get("NEBIUS_API_KEY") or "").strip(),
        nebius_model=nebius_model(),
        nebius_base_url=nebius_base_url(),
        luxor_api_key=(os.environ.get("LUXOR_API_KEY") or "").strip(),
        luxor_api_url=(
            os.environ.get("LUXOR_API_URL") or os.environ.get("LUXOR_API_ENDPOINT") or ""
        ).strip(),
        local_fallback=_flag("ISELOOP_LOCAL_FALLBACK", False),
        job_fixture=(os.environ.get("ISELOOP_JOB_FIXTURE") or "").strip(),
        agent_seed=(os.environ.get("AGENT_SEED") or "").strip(),
        agent_name=(os.environ.get("AGENT_NAME") or "iseloop").strip(),
        agent_handle=(os.environ.get("AGENT_HANDLE") or "").strip(),
        agent_port=int(port),
        agentverse_api_key=(os.environ.get("AGENTVERSE_API_KEY") or "").strip(),
        agent_endpoint=(os.environ.get("AGENT_ENDPOINT") or "").strip(),
        ms_ingest_key=(os.environ.get("MS_INGEST_KEY") or "").strip(),
        ms_project_id=(os.environ.get("MS_PROJECT_ID") or "").strip(),
        ms_ingest_url=(os.environ.get("MS_INGEST_URL") or MS_INGEST_DEFAULT_URL).strip(),
        llm_timeout_seconds=_int("LLM_TIMEOUT_SECONDS", 8),
        agent_sla_seconds=_int("AGENT_SLA_SECONDS", 15),
        job_cache_ttl_seconds=_int("JOB_CACHE_TTL_SECONDS", 600),
        sandbox_exec_timeout=_int("LUXOR_EXEC_TIMEOUT_SECONDS", 8),
        sandbox_create_timeout=_int("LUXOR_CREATE_TIMEOUT_SECONDS", 12),
        sandbox_max_duration=_int("LUXOR_MAX_DURATION_SECONDS", 600),
        data_dir=(os.environ.get("ISELOOP_DATA_DIR") or "data").strip(),
    )
