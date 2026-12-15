"""Admin forum tracking: one post per verification, stage in the title.

The forum post is the admin's single surface: the review (SAI image + fields +
Approve/Edit/Reject) lives in the post's first message, and after approval the
code task (Open Teams + Mark Sent) is posted into the same thread. The post
title always shows the current stage, e.g. "🔍 In Review — VFY-XXXXXX @user".
All forum operations are best-effort: failures log a warning and the classic
text-channel flow remains the fallback.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord

from ..repo import Verification

if TYPE_CHECKING:
    from ..main import AlphaBot

log = logging.getLogger(__name__)

STAGES: dict[str, tuple[str, str]] = {
    "uploaded": ("📥", "Uploaded"),
    "in_review": ("🔍", "In Review"),
    "approved": ("✅", "Approved"),
    "code_sent": ("📩", "Code Sent"),
    "verified": ("🎉", "Verified"),
    "rejected": ("🚫", "Rejected"),
}


def stage_title(vid: str, username: str, stage_key: str) -> str:
    emoji, label = STAGES.get(stage_key, ("•", stage_key.replace("_", " ").title()))
    title = f"{emoji} {label} — {vid} @{username}"
    return title[:100]


async def resolve_username(bot: AlphaBot, verification: Verification) -> str:
    guild = bot.get_guild(verification.guild_id or bot.config.guild_id)
    if guild is not None:
        member = guild.get_member(verification.discord_user_id)
        if member is not None:
            return member.display_name
    return str(verification.discord_user_id)


def forum_channel(bot: AlphaBot) -> discord.ForumChannel | None:
    if not bot.config.forum_channel_id:
        return None
    channel = bot.get_channel(bot.config.forum_channel_id)
    return channel if isinstance(channel, discord.ForumChannel) else None


async def create_forum_review_post(
    bot: AlphaBot, verification: Verification, embed: discord.Embed,
    file: discord.File, view: discord.ui.View,
) -> discord.Thread | None:
    """Create the student's forum post with the review embed/buttons."""
    forum = forum_channel(bot)
    if forum is None:
        return None
    username = await resolve_username(bot, verification)
    # Retake/re-upload cycle: reuse the existing post with a fresh review message.
    if verification.forum_thread_id:
        existing = bot.get_channel(verification.forum_thread_id)
        if isinstance(existing, discord.Thread):
            try:
                await existing.send(
                    content="New photo received — review below.",
                    embed=embed, file=file, view=view,
                )
            except Exception as exc:
                log.warning("forum reuse post failed for %s: %s", verification.id, exc)
                return None
            await set_forum_stage(bot, verification, "in_review")
            return existing
    title = stage_title(verification.id, username, "in_review")
    try:
        result = await forum.create_thread(
            name=title,
            content=f"Verification for <@{verification.discord_user_id}> — review the SAI below, then Approve / Edit / Reject.",
            embed=embed, file=file, view=view,
        )
    except Exception as exc:  # best-effort: text-channel fallback handles it
        log.warning("forum post creation failed for %s: %s", verification.id, exc)
        return None
    thread = getattr(result, "thread", result)  # create_thread returns ThreadWithMessage
    await bot.repo.update(verification.id, forum_thread_id=thread.id)
    return thread


async def set_forum_stage(bot: AlphaBot, verification: Verification, stage_key: str) -> None:
    """Update the post title (and tag, best-effort) to the current stage."""
    if not verification.forum_thread_id:
        return
    thread = bot.get_channel(verification.forum_thread_id)
    if not isinstance(thread, discord.Thread):
        try:
            fetched = await bot.fetch_channel(verification.forum_thread_id)
        except discord.HTTPException:
            return
        if not isinstance(fetched, discord.Thread):
            return
        thread = fetched
    username = await resolve_username(bot, verification)
    title = stage_title(verification.id, username, stage_key)
    try:
        await thread.edit(name=title, reason=f"Alpha Bot stage {stage_key}")
    except Exception as exc:
        log.warning("forum title update failed for %s: %s", verification.id, exc)
        return
    # Best-effort tag sync (tag named like the stage, e.g. "🎉 Verified").
    try:
        forum = forum_channel(bot)
        if forum is not None:
            _emoji, label = STAGES.get(stage_key, ("", stage_key))
            tag = next((t for t in forum.available_tags if label.lower() in t.name.lower()), None)
            if tag is not None:
                await thread.edit(tags=[tag], reason=f"Alpha Bot stage {stage_key}")
    except Exception as exc:
        log.debug("forum tag update skipped for %s: %s", verification.id, exc)
