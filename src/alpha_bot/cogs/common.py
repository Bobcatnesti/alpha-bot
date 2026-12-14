"""Shared helpers for cogs (admin checks, DM/audit helpers, guide image)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

import discord

if TYPE_CHECKING:
    from ..main import AlphaBot

log = logging.getLogger(__name__)


def is_admin(member: discord.Member | discord.User | None, bot: AlphaBot) -> bool:
    """Admins = members with Discord's Administrator permission (server owner
    and anyone granted it). There is deliberately no custom Admin role."""
    if member is None:
        return False
    perms = getattr(member, "guild_permissions", None)
    return bool(perms is not None and perms.administrator)


async def audit(bot: AlphaBot, vid: str, actor: str, action: str, details: dict[str, Any] | None = None) -> None:
    await bot.repo.add_audit(vid, actor, action, details or {})
    channel_id = bot.config.audit_channel_id
    channel = bot.get_channel(channel_id) if channel_id else getattr(bot, "log_channel", None)
    if channel is not None:
        if isinstance(channel, discord.TextChannel):
            try:
                await channel.send(f"`{vid}` **{action}** by {actor} {details or ''}".strip())
            except discord.HTTPException:
                pass


async def send_dm(bot: AlphaBot, user_id: int, content: str = "", embed: discord.Embed | None = None,
                  view: discord.ui.View | None = None, file: discord.File | None = None) -> bool:
    user = bot.get_user(user_id)
    if user is None:
        try:
            user = await bot.fetch_user(user_id)
        except discord.HTTPException:
            return False
    try:
        await user.send(content=content or None, embed=embed, view=view, file=file)
        return True
    except discord.Forbidden:
        return False
    except discord.HTTPException:
        return False


async def get_member(bot: AlphaBot, guild: discord.Guild, user_id: int) -> discord.Member | None:
    member = guild.get_member(user_id)
    if member is None:
        try:
            member = await guild.fetch_member(user_id)
        except discord.NotFound:
            return None
        except discord.HTTPException:
            return None
    return member


def make_guide_image(path: Path) -> Path:
    """Generate the synthetic 'how to photo your SAI' guide (fake values only)."""
    if path.exists():
        return path
    from PIL import Image, ImageDraw

    width, height = 1200, 800
    img = Image.new("RGB", (width, height), (200, 235, 225))
    draw = ImageDraw.Draw(img)
    # Stapled receipt flipped BEHIND the page (beige flap peeking out top-left)
    draw.polygon([(30, 15), (620, 15), (520, 210), (30, 300)], fill=(238, 230, 205), outline=(150, 140, 110))
    draw.ellipse([95, 55, 119, 79], outline=(120, 120, 120), width=3)  # staple
    # Fake invoice sheet
    draw.rectangle([80, 40, 1120, 720], fill=(240, 255, 250), outline=(60, 90, 80), width=4)
    draw.text((110, 60), "STI COLLEGE [BRANCH] — STUDENT ASSESSMENT INVOICE", fill=(20, 40, 30))
    fields = [
        "STUDENT NAME:      DELA CRUZ, JUAN D.",
        "STUDENT NUMBER:    02000123456",
        "MS OFFICE:         DELACRUZ.123456@BRANCH.STI.EDU.PH",
        "PROGRAM / YEAR:    BSIT, 1st Year",
        "SCHOOL YEAR TERM:  2025-2026, 1st Term",
    ]
    for i, line in enumerate(fields):
        draw.text((110, 110 + i * 34), line, fill=(20, 40, 30))
    # Required area highlight (the identity band)
    draw.rectangle([95, 95, 1105, 300], outline=(220, 40, 40), width=6)
    draw.text((110, 315), "INCLUDE THIS WHOLE TOP SECTION IN YOUR PHOTO", fill=(220, 40, 40))
    draw.text((110, 350), "Flat paper - even light - corners aligned.", fill=(60, 60, 60))
    draw.text((110, 382), "FLIP the stapled receipt BEHIND the page (don't remove the staple).", fill=(60, 60, 60))
    draw.text((110, 414), "Left flat it covers 1/3 to 1/2 of the page, incl. the name/number lines.", fill=(60, 60, 60))
    draw.text((110, 470), "The lower half (fees / schedule / signature) is NOT required.", fill=(60, 60, 60))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return path
