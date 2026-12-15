"""Alpha Bot entrypoint.

Run directly (`uv run alpha-bot`) in single-node mode. In multi-node mode run
`uv run alpha-bot-leader` instead — direct runs are refused so two gateway
connections can never fight over the same token.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

import discord
from discord.ext import commands

from . import state as st
from .config import Config, load_config
from .db import init_db
from .leader import LeaseManager, default_node_id
from .repo import Repository
from .discord_log import DISCORD_LOG_HANDLER, ensure_log_channel, flush_loop
from .providers.base import CodeTaskPayload

log = logging.getLogger(__name__)

COGS = [
    "alpha_bot.cogs.onboarding",
    # review.py is views/functions only (instantiated dynamically) — no cog/setup.
    "alpha_bot.cogs.code_tasks",
    "alpha_bot.cogs.cleanup",
]


class AlphaBot(commands.Bot):
    def __init__(self, config: Config):
        self.config = config
        self.repo = Repository(config.db_path)
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        super().__init__(command_prefix=config.command_prefix, intents=intents)
        self._lease_task: asyncio.Task | None = None
        self.log_channel: discord.TextChannel | None = None
        self._log_ready = False
        self._flush_task: asyncio.Task | None = None
        self._api_runner = None

    async def setup_hook(self) -> None:
        self.config.ensure_dirs()
        await init_db(self.config.db_path)
        for ext in COGS:
            await self.load_extension(ext)
        from .cogs.onboarding import StartView
        self.add_view(StartView())  # persistent alpha:start button
        DISCORD_LOG_HANDLER.set_loop(asyncio.get_running_loop())
        self._flush_task = asyncio.create_task(flush_loop(DISCORD_LOG_HANDLER))
        # NOTE: _recover_views runs on first on_ready (needs populated cache).
        if self.config.local_api_enabled:
            from .local_api import start_local_api
            self._api_runner = await start_local_api(self)
        if self.config.node_mode == "auto":
            self._start_lease_guard()

    async def _recover_views(self) -> None:
        """Re-attach buttons to review/task messages after a restart; create
        any missing code task / forum post for records orphaned by a crash."""
        from .cogs.code_tasks import CodeTaskView, create_code_task
        from .cogs.review import ReviewView, create_review_post
        from .cogs import forum as forum_mod

        try:
            await forum_mod.sync_forum_post_tags(self)
        except Exception:
            log.warning("forum tag sync failed", exc_info=True)

        for verification in await self.repo.list_by_states((st.AWAITING_REVIEW,)):
            if (
                self.config.forum_channel_id
                and not verification.forum_thread_id
                and verification.image_path
                and Path(verification.image_path).exists()
            ):
                await create_review_post(self, verification.id, Path(verification.image_path))
                continue
            if verification.review_message_id and verification.review_channel_id:
                channel = self.get_channel(verification.review_channel_id)
                if isinstance(channel, (discord.TextChannel, discord.Thread)):
                    try:
                        message = await channel.fetch_message(verification.review_message_id)
                        await message.edit(view=ReviewView(self, verification.id))
                    except discord.HTTPException:
                        pass
        for verification in await self.repo.list_by_states(
            (st.APPROVED_AWAITING_CODE_TASK, st.AWAITING_CODE_REPLY)
        ):
            if not verification.code_task_message_id:
                if (
                    self.config.forum_channel_id
                    and not verification.forum_thread_id
                    and verification.image_path
                    and Path(verification.image_path).exists()
                ):
                    await create_review_post(self, verification.id, Path(verification.image_path))
                await create_code_task(self, verification.id, actor="recovery")
                if verification.forum_thread_id or self.config.forum_channel_id:
                    from .cogs import forum as forum_mod
                    refreshed = await self.repo.get_verification(verification.id)
                    if refreshed is not None:
                        await forum_mod.set_forum_stage(self, refreshed, "approved")
                continue
            if verification.code_task_message_id and verification.code_task_channel_id:
                channel = self.get_channel(verification.code_task_channel_id)
                if isinstance(channel, (discord.TextChannel, discord.Thread)):
                    payload = CodeTaskPayload(
                        executor=verification.code_executor or "manual",
                        task_id=verification.id,
                        recipient=verification.school_email,
                        message=verification.code_plaintext or "******",
                    )
                    try:
                        message = await channel.fetch_message(verification.code_task_message_id)
                        await message.edit(view=CodeTaskView(
                            self, verification.id,
                            sent=verification.state == st.AWAITING_CODE_REPLY,
                            payload=payload,
                        ))
                    except discord.HTTPException:
                        pass

    def _start_lease_guard(self) -> None:
        token_raw = os.getenv("ALPHA_LEASE_TOKEN", "")
        try:
            token = int(token_raw)
        except ValueError:
            log.error("NODE_MODE=auto child without ALPHA_LEASE_TOKEN; refusing to serve")
            asyncio.get_running_loop().create_task(self.close())
            return
        manager = LeaseManager(self.repo, os.getenv("ALPHA_NODE_ID") or default_node_id(self.config))
        manager.token = token

        async def guard() -> None:
            while True:
                await asyncio.sleep(10)
                if not await manager.heartbeat():
                    log.critical("leader lease lost — closing bot (another node is leader now)")
                    await self.close()
                    return

        self._lease_task = asyncio.create_task(guard())

    async def close(self) -> None:
        if self._api_runner is not None:
            await self._api_runner.cleanup()
        if self._flush_task is not None and not self._flush_task.done():
            self._flush_task.cancel()
        if self._lease_task is not None and not self._lease_task.done():
            self._lease_task.cancel()
        await super().close()

    async def on_ready(self) -> None:
        log.info("logged in as %s (guilds: %s)", self.user, [g.id for g in self.guilds])
        if not self._log_ready:
            self._log_ready = True
            guild = self.get_guild(self.config.guild_id) if self.config.guild_id else None
            if guild is not None:
                self.log_channel = await ensure_log_channel(
                    guild, self.config.log_channel_id
                )
                DISCORD_LOG_HANDLER.set_channel(self.log_channel)
                if self.log_channel is not None:
                    log.info("hidden Discord log channel ready: #%s", self.log_channel.name)
                else:
                    log.warning("hidden Discord log channel unavailable — logging to console only")
                cog = self.get_cog("Onboarding")
                if cog is not None:
                    try:
                        await cog.auto_setup(guild)  # type: ignore[attr-defined]
                    except Exception:
                        log.exception("auto-setup failed (manual alpha!setup still available)")
                try:
                    await self._recover_views()
                except Exception:
                    log.exception("startup recovery failed")
            else:
                log.warning("GUILD_ID unset/unknown — skipping hidden log channel auto-create")
        missing = []
        cfg = self.config
        for name, value in [
            ("GUILD_ID", cfg.guild_id), ("UNVERIFIED_ROLE_ID", cfg.unverified_role_id),
            ("VERIFIED_ROLE_ID", cfg.verified_role_id),
            ("VERIFY_CHANNEL_ID", cfg.verify_channel_id), ("REVIEW_CHANNEL_ID", cfg.review_channel_id),
            ("TASK_CHANNEL_ID", cfg.task_channel_id), ("AUDIT_CHANNEL_ID", cfg.audit_channel_id),
        ]:
            if not value:
                missing.append(name)
        if missing:
            log.warning("unset config keys (features depending on them are degraded): %s", ", ".join(missing))


def run() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    config = load_config()
    logging.getLogger().setLevel(getattr(logging, config.log_level, logging.INFO))
    if not config.token:
        print("DISCORD_TOKEN is empty — copy .env.example to .env and fill it in.", file=sys.stderr)
        raise SystemExit(2)
    if config.node_mode == "auto" and os.getenv("ALPHA_LEADER_CHILD") != "1":
        print(
            "Direct run refused in NODE_MODE=auto (prevents duplicate gateway "
            "connections). Run `uv run alpha-bot-leader` instead.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    DISCORD_LOG_HANDLER.setLevel(getattr(logging, config.discord_log_level, logging.WARNING))
    root = logging.getLogger()
    if DISCORD_LOG_HANDLER not in root.handlers:
        root.addHandler(DISCORD_LOG_HANDLER)
    bot = AlphaBot(config)
    bot.run(config.token)


if __name__ == "__main__":
    run()
