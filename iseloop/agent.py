"""uAgents entrypoint. Mailbox plus the Agent Chat Protocol, for ASI:One."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from uagents import Agent, Context, Model, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    chat_protocol_spec,
)

from iseloop.chat_flow import handle_chat_message
from iseloop.config import load_settings
from iseloop.ingest import ping_unique_sender
from iseloop.pipeline import close_default_runner, run_pipeline

log = logging.getLogger("iseloop.agent")

AGENT_DESCRIPTION = (
    "Finds currently open paid tech jobs for Nigerian junior developers, "
    "scores each match, and writes one ready-to-send pitch for the best role."
)


class HealthStatus(Model):
    status: str
    agent: str


def main() -> None:
    settings = load_settings()
    if not settings.agent_seed:
        raise SystemExit(
            "AGENT_SEED is required so the agent1q address stays stable. "
            "Put it in the environment or .env. Do not commit it."
        )

    readme = Path(__file__).with_name("PROFILE.md")
    agent = Agent(
        name=settings.agent_name,
        seed=settings.agent_seed,
        port=settings.agent_port,
        mailbox=True,
        publish_agent_details=True,
        description=AGENT_DESCRIPTION,
        handle=settings.agent_handle or None,
        readme_path=str(readme.resolve()) if readme.is_file() else None,
        handle_messages_concurrently=True,
    )
    chat_proto = Protocol(spec=chat_protocol_spec)

    @chat_proto.on_message(ChatMessage)
    async def on_chat(ctx: Context, sender: str, msg: ChatMessage) -> None:
        await handle_chat_message(
            ctx,
            sender,
            msg,
            pipeline=lambda text: run_pipeline(text, settings=settings),
            sla_seconds=settings.agent_sla_seconds,
            ping=lambda who: ping_unique_sender(who, settings),
        )

    @chat_proto.on_message(ChatAcknowledgement)
    async def on_ack(ctx: Context, _sender: str, msg: ChatAcknowledgement) -> None:
        ctx.logger.debug("acknowledged %s", msg.acknowledged_msg_id)

    @agent.on_event("startup")
    async def on_startup(ctx: Context) -> None:
        ctx.logger.info("Iseloop address: %s", agent.address)
        if settings.agent_handle:
            ctx.logger.info("ASI:One link (after the handle is live): https://asi1.ai/ai/%s", settings.agent_handle)
        ctx.logger.info("Listening on 0.0.0.0:%s", settings.agent_port)
        if settings.local_fallback:
            ctx.logger.info("ISELOOP_LOCAL_FALLBACK is on. Job scoring stays on this machine.")
        elif settings.luxor_api_key:
            ctx.logger.info("Warming a Luxor sandbox for job fetch and scoring.")
            asyncio.create_task(asyncio.to_thread(_warm_sandbox, settings))
        else:
            ctx.logger.warning("LUXOR_API_KEY is unset. Chats will explain how to configure the sandbox.")

    @agent.on_event("shutdown")
    async def on_shutdown(_ctx: Context) -> None:
        await asyncio.to_thread(close_default_runner)

    @agent.on_rest_get("/health", HealthStatus)
    async def health(_ctx: Context) -> HealthStatus:
        return HealthStatus(status="ok", agent="iseloop")

    @agent.on_rest_get("/", HealthStatus)
    async def root(_ctx: Context) -> HealthStatus:
        return HealthStatus(status="ok", agent="iseloop")

    # publish_manifest makes AgentChatProtocol visible to Agentverse and ASI:One.
    agent.include(chat_proto, publish_manifest=True)
    agent.run()


def _warm_sandbox(settings) -> None:
    try:
        from iseloop.pipeline import default_runner

        runner = default_runner(settings)
        warmup = getattr(runner, "warmup", None)
        if warmup is not None:
            warmup()
    except Exception:
        log.warning("luxor warmup failed", exc_info=True)


if __name__ == "__main__":
    main()
