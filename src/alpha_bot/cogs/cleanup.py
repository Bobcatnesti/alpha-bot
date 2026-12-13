"""Retention cleanup + stale pending expiry (daily loop)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import discord
from discord.ext import commands, tasks

from .. import state as st
from ..repo import iso_after, parse_iso
from . import common

if TYPE_CHECKING:
    from ..main import AlphaBot

log = logging.getLogger(__name__)


class Cleanup(commands.Cog):
    def __init__(self, bot: AlphaBot):
        self.bot = bot

    async def cog_load(self) -> None:
        self.daily.start()

    async def cog_unload(self) -> None:
        self.daily.cancel()

    @tasks.loop(hours=24)
    async def daily(self) -> None:
        await self.run_cleanup()

    @daily.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()

    async def run_cleanup(self) -> None:
        bot = self.bot
        # 1) Delete retained SAI images + their review messages past retention.
        for verification in await bot.repo.due_for_cleanup():
            path = Path(verification.image_path) if verification.image_path else None
            if path is not None:
                path.unlink(missing_ok=True)
            if verification.review_message_id and verification.review_channel_id:
                channel = bot.get_channel(verification.review_channel_id)
                if isinstance(channel, discord.TextChannel):
                    try:
                        message = await channel.fetch_message(verification.review_message_id)
                        await message.delete()
                    except discord.HTTPException:
                        pass
            await bot.repo.update(verification.id, image_path="", image_deleted_at=iso_after(seconds=0))
            await common.audit(bot, verification.id, "bot", "image_retention_deleted")
            log.info("retention-deleted SAI image for %s", verification.id)

        # 2) Expire stale pendings and purge their plaintext codes.
        cutoff_days = bot.config.pending_expiry_days
        pending_states = tuple(st.PENDING)
        for verification in await bot.repo.list_by_states(pending_states):
            updated = parse_iso(verification.updated_at)
            if updated is None:
                continue
            age_days = (datetime.now(timezone.utc) - updated).days
            if age_days >= cutoff_days and verification.state != st.AWAITING_REVIEW:
                await bot.repo.update(
                    verification.id, state=st.EXPIRED, code_plaintext="", code_hash=""
                )
                await common.audit(bot, verification.id, "bot", "pending_expired", {"age_days": age_days})


async def setup(bot: AlphaBot) -> None:
    await bot.add_cog(Cleanup(bot))
