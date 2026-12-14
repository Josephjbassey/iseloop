"""Agent Chat Protocol turn: acknowledge first, then do the work under a time limit."""

from __future__ import annotations

import asyncio
import logging

from uagents import Context
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    TextContent,
)

from iseloop.reply import TIMEOUT_TEXT, render

log = logging.getLogger("iseloop.chat")


async def handle_chat_message(
    ctx: Context,
    sender: str,
    msg: ChatMessage,
    *,
    pipeline,
    sla_seconds: float,
    ping=None,
) -> None:
    """Send ChatAcknowledgement before any search, model call, or sandbox task."""
    await ctx.send(
        sender,
        ChatAcknowledgement(acknowledged_msg_id=msg.msg_id),
    )
    text = msg.text().strip()
    if ping is not None and text:
        asyncio.create_task(_ping(ping, sender))
    if not text:
        await ctx.send(sender, _text_message(render_help()))
        return
    try:
        outcome = await asyncio.wait_for(
            asyncio.to_thread(pipeline, text),
            timeout=sla_seconds,
        )
        body = render(outcome)
    except TimeoutError:
        log.warning("pipeline exceeded %ss", sla_seconds)
        body = TIMEOUT_TEXT
    except Exception:
        log.exception("pipeline failed")
        body = (
            "Iseloop hit an error before it could score roles. "
            "Try again with skills, years, and city. Example: Django, React, 1 year, Lagos"
        )
    await ctx.send(sender, _text_message(body))


async def _ping(ping, sender: str) -> None:
    try:
        await asyncio.to_thread(ping, sender)
    except Exception:
        log.warning("user ping failed", exc_info=True)


def render_help() -> str:
    from iseloop.reply import HELP_TEXT

    return HELP_TEXT


def _text_message(text: str) -> ChatMessage:
    return ChatMessage(content=[TextContent(text=text)])
