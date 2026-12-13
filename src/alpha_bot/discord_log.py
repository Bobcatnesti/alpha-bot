"""Hidden Discord log channel: auto-created by the bot, admins + bot only.

The bot creates (or finds) a private category + `#alpha-logs` channel whose
overwrites deny @everyone and allow only the bot itself and the admin role.
A logging handler batches Python log records into that channel (the bot's
own logbook lives in Discord, next to the #audit-log event trail).

Requires Manage Channels permission; if creation fails the bot keeps logging
to console/stderr and warns once.
"""

from __future__ import annotations

import asyncio
import collections
import logging
import sys
import threading
from typing import Any

import discord

log = logging.getLogger(__name__)

LOG_CHANNEL_NAME = "alpha-logs"
LOG_CATEGORY_NAME = "🔒 Alpha Bot Logs"
LOG_TOPIC = "Alpha Bot logs — admins and bot only. Do not delete."
MAX_DEQUE = 1000
MAX_BATCH_LINES = 60


def build_overwrites(
    guild: discord.Guild, admin_role: discord.Role | None
) -> dict[Any, discord.PermissionOverwrite]:
    """@everyone denied; bot + admin role allowed. Nobody else can see it."""
    overwrites: dict[Any, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(
            view_channel=False, send_messages=False, read_message_history=False
        )
    }
    if guild.me is not None:
        overwrites[guild.me] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            embed_links=True,
            manage_messages=True,
        )
    if admin_role is not None:
        overwrites[admin_role] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            embed_links=True,
            manage_messages=True,
        )
    return overwrites


async def ensure_log_channel(
    guild: discord.Guild,
    admin_role: discord.Role | None,
    configured_channel_id: int = 0,
) -> discord.TextChannel | None:
    """Find or create the hidden log channel. Returns None if not possible."""
    if configured_channel_id:
        channel = guild.get_channel(configured_channel_id)
        if isinstance(channel, discord.TextChannel):
            return channel

    for channel in guild.text_channels:
        if channel.name == LOG_CHANNEL_NAME and (channel.topic or "") == LOG_TOPIC:
            return channel

    overwrites = build_overwrites(guild, admin_role)
    category = next(
        (c for c in guild.categories if c.name == LOG_CATEGORY_NAME), None
    )
    try:
        if category is None:
            category = await guild.create_category(
                LOG_CATEGORY_NAME, overwrites=overwrites, reason="Alpha Bot private logs"
            )
        channel = await guild.create_text_channel(
            LOG_CHANNEL_NAME,
            category=category,
            topic=LOG_TOPIC,
            overwrites=overwrites,
            reason="Alpha Bot private logs (admins + bot only)",
        )
    except discord.HTTPException as exc:
        print(f"[alpha-bot] could not auto-create hidden log channel: {exc}", file=sys.stderr)
        return None
    log.info("created hidden log channel #%s in %s", channel.name, guild.name)
    return channel


class DiscordLogHandler(logging.Handler):
    """Batches log records into the hidden Discord channel.

    Thread-safe: logging may happen on any thread (aiosqlite/OCR executors);
    records are handed to the event loop via call_soon_threadsafe and flushed
    as code-block messages every few seconds.
    """

    def __init__(self, level: int = logging.WARNING):
        super().__init__(level=level)
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        self._queue: collections.deque[str] = collections.deque(maxlen=MAX_DEQUE)
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._channel: discord.TextChannel | None = None
        self._flushing = False

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def set_channel(self, channel: discord.TextChannel | None) -> None:
        self._channel = channel

    def emit(self, record: logging.LogRecord) -> None:
        if self._flushing:
            return  # never recurse while sending to Discord
        try:
            message = self.format(record)
        except Exception:  # noqa: BLE001 - logging must never crash the caller
            self.handleError(record)
            return
        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(self._enqueue, message)
                return
            except RuntimeError:
                pass
        self._enqueue(message)

    def _enqueue(self, message: str) -> None:
        with self._lock:
            self._queue.append(message)

    def pending(self) -> int:
        with self._lock:
            return len(self._queue)

    async def flush_to_discord(self) -> None:
        # NOTE: named flush_to_discord, not flush — logging.Handler.flush()
        # is a synchronous API the logging system calls itself.
        channel = self._channel
        if channel is None:
            return
        with self._lock:
            batch = [self._queue.popleft() for _ in range(min(MAX_BATCH_LINES, len(self._queue)))]
        if not batch:
            return
        # Chunk into <=1900-char code blocks (Discord message limit is 2000).
        chunks: list[str] = []
        current = ""
        for line in batch:
            piece = line[:500] + "\n"
            if len(current) + len(piece) > 1800 and current:
                chunks.append(current)
                current = ""
            current += piece
        if current:
            chunks.append(current)
        self._flushing = True
        try:
            for chunk in chunks:
                await channel.send(f"```log\n{chunk}```")
        except discord.HTTPException as exc:
            print(f"[alpha-bot] discord log flush failed: {exc}", file=sys.stderr)
        finally:
            self._flushing = False


DISCORD_LOG_HANDLER = DiscordLogHandler()


async def flush_loop(handler: DiscordLogHandler, interval: float = 5.0) -> None:
    while True:
        await asyncio.sleep(interval)
        await handler.flush_to_discord()
