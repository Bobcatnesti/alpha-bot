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


def stage_tag(forum: discord.ForumChannel | None, stage_key: str) -> discord.ForumTag | None:
    """The forum's available tag for a stage (None when the forum has none —
    Discord caps available tags at 5, so `rejected` is title-only)."""
    if forum is None:
        return None
    emoji, label = STAGES.get(stage_key, ("", stage_key.replace("_", " ").title()))
    exact = f"{emoji} {label}"
    for tag in forum.available_tags:
        if tag.name == exact:
            return tag
    for tag in forum.available_tags:
        if label.lower() in tag.name.lower():
            return tag
    return None


def stage_key_from_title(title: str | None) -> str | None:
    if not title:
        return None
    for key, (_emoji, label) in STAGES.items():
        if label in title:
            return key
    return None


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
    in_review_tag = stage_tag(forum, "in_review")
    try:
        result = await forum.create_thread(
            name=title,
            content=f"Verification for <@{verification.discord_user_id}> — review the SAI below, then Approve / Edit / Reject.",
            embed=embed, file=file, view=view,
            applied_tags=[in_review_tag] if in_review_tag is not None else [],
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
    # NOTE: discord.py's Thread.edit() takes `applied_tags` (not `tags`) —
    # the old `tags=` kwarg raised TypeError and no tag was ever applied.
    # One combined edit avoids burning the thread-rename rate limit twice.
    tag = stage_tag(forum_channel(bot), stage_key)
    try:
        if tag is not None:
            await thread.edit(name=title, applied_tags=[tag], reason=f"Alpha Bot stage {stage_key}")
        else:
            await thread.edit(name=title, reason=f"Alpha Bot stage {stage_key}")
        return
    except Exception as exc:
        log.warning("forum title update failed for %s: %s", verification.id, exc)
    # Fallback: at least sync the tag without touching the (possibly
    # rate-limited) name.
    if tag is not None:
        try:
            await thread.edit(applied_tags=[tag], reason=f"Alpha Bot stage {stage_key}")
        except Exception as exc:
            log.warning("forum tag update failed for %s: %s", verification.id, exc)


async def sync_forum_post_tags(bot: AlphaBot) -> int:
    """Repair pass: apply the stage tag each existing forum post's title
    already claims (e.g. posts stuck untagged from before the `tags=` bug).
    Returns how many posts were fixed. Best-effort per thread."""
    forum = forum_channel(bot)
    if forum is None:
        return 0
    threads: dict[int, discord.Thread] = {t.id: t for t in forum.threads}
    try:
        async for thread in forum.archived_threads(limit=100):
            threads[thread.id] = thread
    except Exception as exc:
        log.debug("archived forum thread enumeration skipped: %s", exc)
    fixed = 0
    for thread in threads.values():
        stage_key = stage_key_from_title(thread.name)
        if stage_key is None:
            continue
        tag = stage_tag(forum, stage_key)
        if tag is None:
            continue
        if [t.id for t in thread.applied_tags] == [tag.id]:
            continue
        try:
            await thread.edit(applied_tags=[tag], reason="Alpha Bot tag sync")
            fixed += 1
            log.info("forum tag repaired: %s -> %s", thread.name, tag.name)
        except Exception as exc:
            log.warning("forum tag repair failed for %s: %s", thread.name, exc)
    return fixed
