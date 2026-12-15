"""Teams code tasks: generation, Mark Sent, reissue, code checking, scrape."""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from .. import state as st
from ..providers.base import CodeTaskPayload
from ..providers.extension import extension_payload
from ..providers.manual import manual_payload
from ..repo import Verification, iso_after, now_iso, parse_iso
from . import common, forum

if TYPE_CHECKING:
    from ..main import AlphaBot

log = logging.getLogger(__name__)
CODE_RE = re.compile(r"^\d{6}$")


def hash_code(vid: str, code: str) -> str:
    return hashlib.sha256(f"{vid}:{code}".encode()).hexdigest()


def generate_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def _payload_for(executor: str, vid: str, recipient: str, code: str) -> CodeTaskPayload:
    if executor == "extension":
        return extension_payload(vid, recipient, code)
    if executor == "scrape":
        # Bot-side scrape uses the same payload; executor label drives TTLs/UI.
        from ..providers.base import build_message
        return CodeTaskPayload(executor="scrape", task_id=vid, recipient=recipient,
                               message=build_message(code, vid))
    return manual_payload(vid, recipient, code)


def build_task_embed(verification: Verification, payload: CodeTaskPayload, status: str) -> discord.Embed:
    embed = discord.Embed(
        title=f"Teams code task {verification.id}",
        description=(
            f"Student: <@{verification.discord_user_id}>\n"
            f"Executor: **{payload.executor}** • Target: **Teams** • Status: **{status}**"
        ),
        color=discord.Color.blurple(),
    )
    embed.add_field(name="Send to (school Teams account)", value=f"`{payload.recipient}`", inline=False)
    embed.add_field(name="Message to send", value=f"```\n{payload.message}\n```", inline=False)
    if payload.executor == "manual":
        steps = "1. Open Teams → New chat → paste the address above.\n2. Paste the message.\n3. Press **Send**.\n4. Click **Mark Sent** here."
    elif payload.executor == "extension":
        steps = "1. Click the Teams button below.\n2. The extension fills the chat — verify it's the right person.\n3. Press **Send** in Teams. The extension will mark this task sent automatically."
    else:
        steps = "Press **Auto-send (scrape)** — the bot sends via Teams itself. On failure it falls back to a manual task."
    embed.add_field(name="Instructions", value=steps, inline=False)
    if verification.code_expires_at:
        embed.set_footer(text=f"Code expires at {verification.code_expires_at} (UTC)")
    return embed


async def create_code_task(bot: AlphaBot, vid: str, actor: str = "bot") -> discord.Message | None:
    verification = await bot.repo.get_verification(vid)
    if verification is None or verification.state != st.APPROVED_AWAITING_CODE_TASK:
        return None
    cfg = bot.config
    executor = cfg.code_default_executor if cfg.code_default_executor in {"manual", "extension", "scrape"} else "manual"
    code = generate_code()
    payload = _payload_for(executor, vid, verification.school_email, code)
    created = now_iso()
    expires = iso_after(minutes=cfg.code_ttl_minutes(executor))
    await bot.repo.update(
        vid, code_hash=hash_code(vid, code), code_plaintext=code, code_created_at=created,
        code_expires_at=expires, code_executor=executor, code_target="teams", code_sent_at="",
    )
    verification = await bot.repo.get_verification(vid)
    assert verification is not None
    # Primary surface: post the task into the student's admin forum thread.
    channel: discord.TextChannel | discord.Thread | None = None
    if verification.forum_thread_id:
        fetched = bot.get_channel(verification.forum_thread_id)
        if isinstance(fetched, discord.Thread):
            channel = fetched
    if channel is None:
        channel_id = cfg.task_channel_id or cfg.review_channel_id or cfg.audit_channel_id
        fetched = bot.get_channel(channel_id) if channel_id else None
        if fetched is None and channel_id:
            try:
                fetched = await bot.fetch_channel(channel_id)
            except discord.HTTPException:
                fetched = None
        if isinstance(fetched, (discord.TextChannel, discord.Thread)):
            channel = fetched
    if channel is None:
        log.error("task channel not configured/found for %s", vid)
        return None
    view = CodeTaskView(bot, vid, payload=payload)
    message = await channel.send(
        f"Code task for <@{verification.discord_user_id}>",
        embed=build_task_embed(verification, payload, "pending send"),
        view=view,
    )
    await bot.repo.update(vid, code_task_channel_id=channel.id, code_task_message_id=message.id)
    await common.audit(bot, vid, actor, "code_task_created", {"executor": executor, "target": "teams"})
    return message


async def mark_code_sent(bot: AlphaBot, vid: str, actor: str) -> bool:
    verification = await bot.repo.get_verification(vid)
    if verification is None:
        return False
    moved = await bot.repo.transition(
        vid, (st.APPROVED_AWAITING_CODE_TASK, st.AWAITING_CODE_REPLY), st.AWAITING_CODE_REPLY,
        code_sent_at=now_iso(),
    )
    if not moved:
        return False
    await common.audit(bot, vid, actor, "code_marked_sent")
    await forum.set_forum_stage(bot, verification, "code_sent")
    payload = _payload_for(verification.code_executor or "manual", vid,
                           verification.school_email, verification.code_plaintext or "******")
    await _restamp_task(bot, vid, payload, "code sent — awaiting student's reply")
    await common.send_dm(
        bot, verification.discord_user_id,
        embed=discord.Embed(
            title="Check your school Teams account",
            description=(
                "We sent your verification code to your school Teams account. "
                "Copy it and reply here with just the 6-digit code."
            ),
            color=discord.Color.green(),
        ),
    )
    return True


async def _restamp_task(bot: AlphaBot, vid: str, payload: CodeTaskPayload, status: str) -> None:
    verification = await bot.repo.get_verification(vid)
    if verification is None or not verification.code_task_message_id:
        return
    channel = bot.get_channel(verification.code_task_channel_id or bot.config.task_channel_id)
    if not isinstance(channel, (discord.TextChannel, discord.Thread)):
        return
    try:
        message = await channel.fetch_message(verification.code_task_message_id)
        await message.edit(
            embed=build_task_embed(verification, payload, status),
            view=CodeTaskView(bot, vid, sent=("awaiting" in status), payload=payload),
        )
    except discord.HTTPException:
        pass


class CodeTaskView(discord.ui.View):
    def __init__(self, bot: AlphaBot, vid: str, sent: bool = False,
                 payload: CodeTaskPayload | None = None):
        super().__init__(timeout=None)
        self.bot = bot
        self.vid = vid
        self.mark_sent.custom_id = f"alpha:task:{vid}:sent"
        self.reissue.custom_id = f"alpha:task:{vid}:reissue"
        self.scrape.custom_id = f"alpha:task:{vid}:scrape"
        self.cancel.custom_id = f"alpha:task:{vid}:cancel"
        if sent:
            self.mark_sent.disabled = True
            self.scrape.disabled = True
        if not bot.config.scrape_enabled:
            self.scrape.disabled = True
        if payload is not None:
            self.add_item(discord.ui.Button(
                label="Open Teams", style=discord.ButtonStyle.link, emoji="💬",
                url=payload.teams_url(bot.config.teams_url),
            ))

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if not common.is_admin(interaction.user, self.bot):
            await interaction.response.send_message("Admins only.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Mark Sent", style=discord.ButtonStyle.success, emoji="📨")
    async def mark_sent(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        if await mark_code_sent(self.bot, self.vid, actor="admin"):
            await interaction.followup.send("Marked sent — the student has been notified.", ephemeral=True)
        else:
            await interaction.followup.send("This task is no longer awaiting sending.", ephemeral=True)

    @discord.ui.button(label="Reissue code", style=discord.ButtonStyle.secondary, emoji="🔁")
    async def reissue(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        verification = await self.bot.repo.get_verification(self.vid)
        if verification is None or verification.state not in (
            st.APPROVED_AWAITING_CODE_TASK, st.AWAITING_CODE_REPLY
        ):
            await interaction.followup.send("Cannot reissue for this record now.", ephemeral=True)
            return
        created = parse_iso(verification.code_created_at)
        if created and (datetime.now(timezone.utc) - created).total_seconds() < self.bot.config.code_resend_cooldown_seconds:
            await interaction.followup.send("Please wait a bit before reissuing (cooldown).", ephemeral=True)
            return
        executor = verification.code_executor or "manual"
        code = generate_code()
        await self.bot.repo.update(
            self.vid, code_hash=hash_code(self.vid, code), code_plaintext=code,
            code_created_at=now_iso(), code_expires_at=iso_after(minutes=self.bot.config.code_ttl_minutes(executor)),
            code_attempts=0, code_sent_at="", state=st.APPROVED_AWAITING_CODE_TASK,
        )
        payload = _payload_for(executor, self.vid, verification.school_email, code)
        await _restamp_task(self.bot, self.vid, payload, "pending send (reissued code)")
        await common.audit(self.bot, self.vid, "admin", "code_reissued", {"executor": executor})
        await interaction.followup.send("New code issued — please (re)send it via Teams, then Mark Sent.", ephemeral=True)

    @discord.ui.button(label="Auto-send (scrape)", style=discord.ButtonStyle.secondary, emoji="🤖")
    async def scrape(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        if not self.bot.config.scrape_enabled:
            await interaction.response.send_message("Scrape is disabled (SCRAPE_ENABLED). Use manual/extension.", ephemeral=True)
            return
        verification = await self.bot.repo.get_verification(self.vid)
        if verification is None or verification.state != st.APPROVED_AWAITING_CODE_TASK:
            await interaction.response.send_message("Task is not awaiting sending.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        payload = _payload_for("scrape", self.vid, verification.school_email,
                               verification.code_plaintext or "")
        try:
            from ..providers.scrape import TeamsScrapeProvider
            profile = Path(self.bot.config.data_dir) / "browser-profile"
            provider = TeamsScrapeProvider(profile, headless=self.bot.config.scrape_headless)
            await provider.send(payload)
        except Exception as exc:
            log.warning("scrape failed for %s: %s", self.vid, exc)
            await common.audit(self.bot, self.vid, "scrape", "scrape_failed", {"error": str(exc)[:300]})
            await interaction.followup.send(
                "Scrape failed — the task stays open for manual/extension sending. "
                "Details are in the audit log.", ephemeral=True)
            return
        if await mark_code_sent(self.bot, self.vid, actor="scrape"):
            await interaction.followup.send("Scrape sent the code via Teams.", ephemeral=True)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, emoji="🛑")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        moved = await self.bot.repo.transition(
            self.vid, (st.APPROVED_AWAITING_CODE_TASK, st.AWAITING_CODE_REPLY), st.CANCELLED,
            code_plaintext="", code_hash="",
        )
        if not moved:
            await interaction.followup.send("Cannot cancel this record now.", ephemeral=True)
            return
        await common.audit(self.bot, self.vid, "admin", "verification_cancelled")
        verification = await self.bot.repo.get_verification(self.vid)
        if verification is not None:
            await common.send_dm(self.bot, verification.discord_user_id,
                                 "Your verification was cancelled by an admin. Contact staff if this is a mistake.")
        await interaction.followup.send("Cancelled.", ephemeral=True)


class CodeTasks(commands.Cog):
    def __init__(self, bot: AlphaBot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.webhook_id:
            return
        is_dm = isinstance(message.channel, discord.DMChannel)
        is_thread = isinstance(message.channel, discord.Thread)
        if not (is_dm or is_thread):
            return
        text = re.sub(r"[\s-]", "", (message.content or "").strip())
        if not CODE_RE.match(text):
            return
        cfg = self.bot.config
        guild_id = message.guild.id if message.guild else cfg.guild_id
        verification = await self.bot.repo.get_active_by_user(message.author.id, guild_id)
        if verification is None or verification.state != st.AWAITING_CODE_REPLY:
            return
        vid = verification.id
        code = text
        expires = parse_iso(verification.code_expires_at)
        if expires is not None and datetime.now(timezone.utc) > expires:
            await self.bot.repo.update(vid, state=st.APPROVED_AWAITING_CODE_TASK,
                                       code_plaintext="", code_hash="")
            await common.audit(self.bot, vid, "bot", "code_expired")
            payload = _payload_for(verification.code_executor or "manual", vid,
                                   verification.school_email, "expired")
            await _restamp_task(self.bot, vid, payload, "code expired — reissue needed")
            await message.channel.send("That code has expired. We've asked an admin to issue a new one — please wait.")
            return
        if verification.code_attempts >= cfg.max_code_attempts:
            await message.channel.send("Too many incorrect attempts. An admin needs to reset this — please wait or press Talk to an admin.")
            return
        if verification.code_hash and secrets.compare_digest(hash_code(vid, code), verification.code_hash):
            moved = await self.bot.repo.transition(
                vid, st.AWAITING_CODE_REPLY, st.VERIFIED,
                code_plaintext="", code_hash="", verified_at=now_iso(),
            )
            if not moved:
                return
            await self._grant_verified(verification)
            payload = _payload_for(verification.code_executor or "manual", vid,
                                   verification.school_email, "******")
            await _restamp_task(self.bot, vid, payload, "VERIFIED ✅")
            await common.audit(self.bot, vid, "student", "verified")
            await forum.set_forum_stage(self.bot, verification, "verified")
            await message.channel.send("✅ You're verified! Welcome to Alpha — full access unlocked.")
            return
        attempts = verification.code_attempts + 1
        await self.bot.repo.update(vid, code_attempts=attempts)
        await common.audit(self.bot, vid, "bot", "wrong_code_attempt", {"attempts": attempts})
        remaining = cfg.max_code_attempts - attempts
        if remaining <= 0:
            await self.bot.repo.update(vid, state=st.APPROVED_AWAITING_CODE_TASK, code_plaintext="", code_hash="")
            payload = _payload_for(verification.code_executor or "manual", vid,
                                   verification.school_email, "locked")
            await _restamp_task(self.bot, vid, payload, "locked (too many attempts) — reissue to reset")
            await message.channel.send("Incorrect too many times. An admin will need to reissue your code.")
        else:
            await message.channel.send(f"That code isn't right. {remaining} attempt(s) left — check your school Teams messages.")

    async def _grant_verified(self, verification: Verification) -> None:
        cfg = self.bot.config
        guild = self.bot.get_guild(verification.guild_id or cfg.guild_id)
        if guild is None:
            return
        member = await common.get_member(self.bot, guild, verification.discord_user_id)
        if member is None:
            log.warning("verified user %s not found in guild %s", verification.discord_user_id, guild.id)
            return
        if cfg.verified_role_id:
            role = guild.get_role(cfg.verified_role_id)
            if role is not None:
                try:
                    await member.add_roles(role, reason=f"Alpha verified {verification.id}")
                except discord.HTTPException as exc:
                    log.warning("could not assign verified role: %s", exc)
        if cfg.unverified_role_id:
            role = guild.get_role(cfg.unverified_role_id)
            if role is not None:
                try:
                    await member.remove_roles(role, reason="Alpha verified")
                except discord.HTTPException:
                    pass


async def setup(bot: AlphaBot) -> None:
    await bot.add_cog(CodeTasks(bot))
