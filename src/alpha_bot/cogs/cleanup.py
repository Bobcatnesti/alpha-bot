"""Retention cleanup + stale pending expiry (daily loop).

Auto-delete policy for posts that are no longer needed:

1. Retention due (``image_delete_at`` passed): delete the local SAI file, the
   review message (SAI image + buttons) and the code-task message (contains
   the plaintext code) wherever they live — text channel or forum thread.
2. If the verification is terminal (verified / rejected / expired /
   cancelled) the whole admin forum post is deleted too and the stored
   ``forum_thread_id`` is cleared, so the forum does not pile up finished
   posts forever. A rejected student who retries later simply gets a fresh
   post. Set ``POST_RETENTION_DAYS=0`` to keep posts forever instead.
3. Daily sweep of the forum for posts that are no longer needed even though
   the DB-driven pass cannot see them: duplicates/orphans whose canonical
   post is a different thread (or whose DB record is gone), once terminal or
   past ``POST_RETENTION_DAYS``. Live/non-terminal canonical posts are
   never touched.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import discord
from discord.ext import commands, tasks

from .. import state as st
from ..repo import iso_after, parse_iso
from . import common
from .forum import forum_channel

if TYPE_CHECKING:
    from ..main import AlphaBot

log = logging.getLogger(__name__)

VID_RE = re.compile(r"(VFY-[A-Z0-9]+)")


def parse_vid_from_title(name: str | None) -> str | None:
    if not name:
        return None
    match = VID_RE.search(name)
    return match.group(1) if match else None


def post_deletion_reason(
    *,
    state: str | None,
    has_record: bool,
    canonical: bool,
    age_days: int,
    retention_days: int,
    retention_due: bool,
) -> str | None:
    """Pure decision: why (if at all) a forum post should be auto-deleted."""
    if retention_days <= 0:
        return None
    if not has_record:
        return "orphan" if age_days >= retention_days else None
    if not canonical:
        if state in st.TERMINAL or age_days >= retention_days:
            return "duplicate"
        return None
    if state in st.TERMINAL and (retention_due or age_days >= retention_days):
        return "retention"
    return None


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

    # -- helpers -----------------------------------------------------------

    async def _resolve_channel(self, channel_id: int) -> discord.abc.GuildChannel | None:
        bot = self.bot
        channel = bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await bot.fetch_channel(channel_id)
            except discord.HTTPException:
                return None
        return channel

    async def _delete_message(self, channel_id: int, message_id: int) -> bool:
        if not channel_id or not message_id:
            return False
        channel = await self._resolve_channel(channel_id)
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return False
        try:
            message = await channel.fetch_message(message_id)
            await message.delete()
            return True
        except discord.HTTPException:
            return False

    async def _delete_thread_by_id(self, thread_id: int) -> bool:
        """True when the thread is gone (deleted now or already missing)."""
        if not thread_id:
            return False
        channel = await self._resolve_channel(thread_id)
        if not isinstance(channel, discord.Thread):
            return False
        try:
            await channel.delete()
            return True
        except discord.NotFound:
            return True
        except discord.HTTPException as exc:
            log.warning("auto-delete forum post %s failed: %s", thread_id, exc)
            return False

    # -- main pass ----------------------------------------------------------

    async def run_cleanup(self) -> None:
        bot = self.bot
        # 1) Retention: SAI files, review/task messages, finished forum posts.
        for verification in await bot.repo.due_for_cleanup():
            path = Path(verification.image_path) if verification.image_path else None
            if path is not None:
                path.unlink(missing_ok=True)
            terminal = verification.state in st.TERMINAL
            post_deleted = False
            if (
                terminal
                and bot.config.post_retention_days > 0
                and verification.forum_thread_id
            ):
                post_deleted = await self._delete_thread_by_id(verification.forum_thread_id)
            if post_deleted:
                await bot.repo.update(
                    verification.id,
                    forum_thread_id=0,
                    image_path="",
                    image_deleted_at=iso_after(seconds=0),
                )
                await common.audit(
                    bot, verification.id, "bot", "forum_post_auto_deleted",
                    {"reason": "retention", "thread_id": verification.forum_thread_id},
                )
            else:
                await self._delete_message(
                    verification.review_channel_id, verification.review_message_id
                )
                await self._delete_message(
                    verification.code_task_channel_id, verification.code_task_message_id
                )
                await bot.repo.update(
                    verification.id, image_path="", image_deleted_at=iso_after(seconds=0)
                )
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

        # 3) Sweep the forum for orphan/duplicate posts no longer needed.
        await self._sweep_forum_posts()

    async def _sweep_forum_posts(self) -> None:
        bot = self.bot
        retention_days = bot.config.post_retention_days
        if retention_days <= 0:
            return
        forum = forum_channel(bot)
        if forum is None:
            return
        threads: dict[int, discord.Thread] = {t.id: t for t in forum.threads}
        try:
            fetched = await forum.fetch_active_threads()
        except Exception as exc:  # best-effort: cached threads still usable
            log.debug("forum active-thread fetch skipped: %s", exc)
            fetched = []
        for thread in fetched or []:
            threads[thread.id] = thread

        now = datetime.now(timezone.utc)
        for thread in threads.values():
            vid = parse_vid_from_title(thread.name)
            if not vid:
                continue
            record = await bot.repo.get_verification(vid)
            canonical = bool(record and record.forum_thread_id == thread.id)
            created = thread.created_at
            age_days = (now - created).days if created is not None else 0
            retention_due = False
            if record is not None and record.image_delete_at:
                due_at = parse_iso(record.image_delete_at)
                retention_due = due_at is not None and due_at <= now
            reason = post_deletion_reason(
                state=record.state if record else None,
                has_record=record is not None,
                canonical=canonical,
                age_days=age_days,
                retention_days=retention_days,
                retention_due=retention_due,
            )
            if reason is None:
                continue
            try:
                await thread.delete()
            except discord.NotFound:
                pass  # already gone — that is the goal
            except discord.HTTPException as exc:
                log.warning("auto-delete stale forum post %s (%s) failed: %s", thread.id, vid, exc)
                continue
            if record is not None and canonical:
                await bot.repo.update(record.id, forum_thread_id=0)
            await common.audit(
                bot, vid, "bot", "forum_post_auto_deleted",
                {"reason": reason, "thread_id": thread.id},
            )
            log.info("auto-deleted forum post %s for %s (%s)", thread.id, vid, reason)


async def setup(bot: AlphaBot) -> None:
    await bot.add_cog(Cleanup(bot))
