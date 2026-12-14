"""Print the stable agent1q address for AGENT_SEED, and optionally register it.

Mailbox setup (the path these docs recommend for ASI:One) does not need this
script to call Agentverse. Run the agent, open the inspector URL, and choose
Connect, then Mailbox.

`--register` calls register_chat_agent when AGENTVERSE_API_KEY and
AGENT_ENDPOINT are both set. AGENT_ENDPOINT must be a public https URL.
"""

from __future__ import annotations

import argparse
import sys

from uagents_core.identity import Identity

from iseloop.config import load_settings


def address_for_seed(seed: str) -> str:
    """Same derivation Agent(seed=...) uses: Identity.from_seed(seed, 0)."""
    return Identity.from_seed(seed, 0).address


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show the Iseloop agent address.")
    parser.add_argument(
        "--register",
        action="store_true",
        help="Register a public endpoint with Agentverse. Requires AGENTVERSE_API_KEY and AGENT_ENDPOINT.",
    )
    args = parser.parse_args(argv)
    settings = load_settings()
    if not settings.agent_seed:
        print("AGENT_SEED is missing. Set it before printing an address.", file=sys.stderr)
        return 1

    address = address_for_seed(settings.agent_seed)
    print(f"address: {address}")
    if settings.agent_handle:
        print(f"asi_one: https://asi1.ai/ai/{settings.agent_handle}")
    else:
        print("asi_one: set AGENT_HANDLE, then open https://asi1.ai/ai/<handle> after Agentverse shows that handle")
    _report_env(settings)

    if not args.register:
        print("Mailbox: run python -m iseloop.agent, open the inspector URL, choose Connect, then Mailbox.")
        return 0

    if not settings.agentverse_api_key or not settings.agent_endpoint:
        print(
            "Refusing to register. Set AGENTVERSE_API_KEY and AGENT_ENDPOINT (public https URL).",
            file=sys.stderr,
        )
        return 1

    from uagents_core.utils.registration import (
        RegistrationRequestCredentials,
        register_chat_agent,
    )

    from iseloop.agent import AGENT_DESCRIPTION

    profile = ""
    from pathlib import Path

    readme = Path(__file__).with_name("PROFILE.md")
    if readme.is_file():
        profile = readme.read_text(encoding="utf-8")
    ok = register_chat_agent(
        name=settings.agent_name,
        endpoint=settings.agent_endpoint,
        active=True,
        credentials=RegistrationRequestCredentials(
            agentverse_api_key=settings.agentverse_api_key,
            agent_seed_phrase=settings.agent_seed,
        ),
        description=AGENT_DESCRIPTION,
        readme=profile or None,
        starter_prompts=["Django, React, 1 year, Lagos"],
    )
    print(f"register_chat_agent: {'ok' if ok else 'returned false'}")
    return 0 if ok else 1


def _report_env(settings) -> None:
    flags = {
        "NEBIUS_API_KEY": bool(settings.nebius_api_key),
        "LUXOR_API_KEY": bool(settings.luxor_api_key),
        "AGENTVERSE_API_KEY": bool(settings.agentverse_api_key),
        "AGENT_ENDPOINT": bool(settings.agent_endpoint),
        "MS_INGEST_KEY": bool(settings.ms_ingest_key),
        "MS_PROJECT_ID": bool(settings.ms_project_id),
        "ISELOOP_LOCAL_FALLBACK": settings.local_fallback,
    }
    for name, present in flags.items():
        print(f"{name}: {'set' if present else 'missing'}")
    print(f"NEBIUS_MODEL: {settings.nebius_model}")
    print(f"NEBIUS_BASE_URL: {settings.nebius_base_url}")


if __name__ == "__main__":
    raise SystemExit(main())
