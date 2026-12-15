"""Onboarding: join handling, Start button, SAI upload intake, OCR routing."""

from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from .. import state as st
from ..ocr.extract import analyze_sai
from ..ocr.quality import FEEDBACK
from ..ocr.validate import branch_allowed, normalize_email, normalize_student_number
from ..repo import iso_after
from ..repo import Verification
from . import common

if TYPE_CHECKING:
    from ..main import AlphaBot

log = logging.getLogger(__name__)

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
MAX_ATTACHMENT_BYTES = 12 * 1024 * 1024
START_VIEW_ID = "alpha:start"


def instructions_embed() -> discord.Embed:
    embed = discord.Embed(
        title="Alpha verification — upload your SAI",
        description=(
            "Please send a clear photo of your **Student Assessment Invoice** here.\n\n"
            "Include the whole top section: STI header, Student Name, Student Number, "
            "MS Office email, Program/Year, School Year & Term. The lower half "
            "(fees/schedule/signature) is not required.\n\n"
            "Tips: paper flat • even light, no shadows • corners aligned • **flip the "
            "stapled receipt over behind the page** (it's stapled at the top-left logo "
            "and covers a third to half of the page when left flat — don't remove the staple)."
        ),
        color=discord.Color.brand_green(),
    )
    embed.set_footer(text="Your photo is only seen by the admins and is deleted after 30 days.")
    return embed


class TalkToAdminView(discord.ui.View):
    def __init__(self, bot: AlphaBot, vid: str, user_id: int):
        super().__init__(timeout=None)
        self.bot = bot
        self.vid = vid
        self.user_id = user_id

    @discord.ui.button(label="Talk to an admin", style=discord.ButtonStyle.secondary, emoji="🙋")
    async def talk(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("This button is for the student verifying.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        channel_id = self.bot.config.review_channel_id or self.bot.config.audit_channel_id
        if channel_id:
            channel = self.bot.get_channel(channel_id)
            if isinstance(channel, discord.TextChannel):
                await channel.send(
                    f"🙋 **Manual help requested** — {interaction.user.mention} (`{self.vid}`). "
                    "Please assist them in their DM/thread."
                )
        await common.audit(self.bot, self.vid, "student", "admin_help_requested")
        button.disabled = True
        await interaction.edit_original_response(view=self)
        await interaction.followup.send("An admin has been notified and will help you here.", ephemeral=True)


class StartView(discord.ui.View):
    """Persistent 'Start Verification' button (custom_id alpha:start)."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Start Verification", style=discord.ButtonStyle.primary, emoji="✅",
                       custom_id=START_VIEW_ID)
    async def start(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        bot: AlphaBot = interaction.client  # type: ignore[assignment]
        user_id = interaction.user.id
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Please start from the server's #verify-here channel.", ephemeral=True)
            return
        guild_id = guild.id
        verification = await bot.repo.get_or_create_active(user_id, guild_id)
        if verification.state != st.AWAITING_SAI:
            await interaction.response.send_message(
                f"Your verification is already in progress (status: `{verification.state}`, ref `{verification.id}`). "
                "Check your DMs or this server's verification thread.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        # Open a private thread in #verify-here and guide the student there.
        channel = None
        if bot.config.verify_channel_id:
            ch = bot.get_channel(bot.config.verify_channel_id)
            if isinstance(ch, discord.TextChannel):
                channel = ch
        if channel is None and isinstance(interaction.channel, discord.TextChannel):
            channel = interaction.channel
        if channel is not None:
            try:
                thread = await channel.create_thread(
                    name=f"verify-{user_id % 100000:05d}",
                    type=discord.ChannelType.private_thread,
                    invitable=False,
                )
                await thread.add_user(interaction.user)
                await bot.repo.update(verification.id, thread_id=thread.id)
                await thread.send(
                    content=interaction.user.mention,
                    embed=instructions_embed(),
                    view=TalkToAdminView(bot, verification.id, user_id),
                )
                await interaction.followup.send(
                    f"I opened your private verification thread: {thread.mention}", ephemeral=True
                )
                await common.audit(bot, verification.id, "student", "verification_started_thread")
                return
            except discord.HTTPException as exc:
                log.warning("could not create verify thread for %s: %s", user_id, exc)
        await interaction.followup.send(
            "I sent you a DM — please upload your SAI photo there. "
            "(If DMs are closed, enable them for this server, then press this button again.)",
            ephemeral=True,
        )
        await common.send_dm(bot, user_id, embed=instructions_embed(),
                             view=TalkToAdminView(bot, verification.id, user_id))


def setup_embed() -> discord.Embed:
    return discord.Embed(
        title="New here? Verify to enter",
        description=(
            "Press **Start Verification** below. You'll upload a photo of your "
            "Student Assessment Invoice (top section is enough), an admin will "
            "review it, then you'll confirm a code sent to your school Teams "
            "account. Takes a few minutes."
        ),
        color=discord.Color.blurple(),
    )


class Onboarding(commands.Cog):
    def __init__(self, bot: AlphaBot):
        self.bot = bot
        self._auto_setup_done = False

    # -- setup ------------------------------------------------------------
    async def _enforce_unverified_lockout(
        self, guild: discord.Guild, reply_channel: discord.TextChannel | None = None,
        verify_channel_id: int = 0,
    ) -> tuple[int, int]:
        """Unverified members: deny view/send/read everywhere except the
        verify channel, which they may view (button works) but not post in.
        Verified members are explicitly allowed in normal channels.
        Administrators bypass overwrites in Discord, so admins are unaffected.
        """
        cfg = self.bot.config
        unverified = guild.get_role(cfg.unverified_role_id) if cfg.unverified_role_id else None
        verified = guild.get_role(cfg.verified_role_id) if cfg.verified_role_id else None
        if unverified is None:
            if reply_channel is not None:
                await reply_channel.send("UNVERIFIED_ROLE_ID is not set/found — skipping lockout. Set the IDs in .env and re-run.")
            return (0, 0)
        verify_channel_id = verify_channel_id or cfg.verify_channel_id or (reply_channel.id if reply_channel else 0)
        applied = 0
        failed = 0
        channels = [c for c in guild.channels if isinstance(c, (discord.TextChannel, discord.VoiceChannel))]
        for channel in channels:
            is_verify = channel.id == verify_channel_id
            # NOTE: only set overwrite fields the bot itself was granted at
            # invite time — including thread/TTS bits it lacks makes Discord
            # reject the whole overwrite with 403 Missing Permissions.
            if is_verify:
                overwrite = discord.PermissionOverwrite(
                    view_channel=True, send_messages=False, read_message_history=True,
                    add_reactions=False, connect=False,
                )
            else:
                overwrite = discord.PermissionOverwrite(
                    view_channel=False, send_messages=False, read_message_history=False,
                    add_reactions=False, connect=False,
                )
            try:
                await channel.set_permissions(unverified, overwrite=overwrite, reason="Alpha unverified lockout")
                applied += 1
            except discord.HTTPException as exc:
                failed += 1
                log.warning("lockout overwrite failed for #%s: %s", channel.name, exc)
            if verified is not None:
                v_overwrite = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True, connect=True,
                )
                try:
                    await channel.set_permissions(verified, overwrite=v_overwrite, reason="Alpha verified access")
                except discord.HTTPException as exc:
                    log.warning("verified overwrite failed for #%s: %s", channel.name, exc)
        return (applied, failed)

    async def auto_setup(self, guild: discord.Guild) -> None:
        """Automatic startup setup (no admin command needed): apply the
        Unverified lockout, post the Start Verification embed if it's missing
        from #verify-here, and DM existing Unverified members who have no
        active verification yet. Runs once per process."""
        if self._auto_setup_done:
            return
        self._auto_setup_done = True
        cfg = self.bot.config
        channel = guild.get_channel(cfg.verify_channel_id) if cfg.verify_channel_id else None
        if not isinstance(channel, discord.TextChannel):
            channel = next((c for c in guild.text_channels if c.name == "verify-here"), None)
        if channel is None:
            log.warning("auto-setup: no #verify-here channel found in %s", guild.name)
            return
        applied, failed = await self._enforce_unverified_lockout(guild, channel, channel.id)
        log.info("auto-setup lockout: applied=%s failed=%s guild=%s", applied, failed, guild.name)
        # Post the setup embed only if no live Start button exists recently.
        found = False
        async for msg in channel.history(limit=50):
            if msg.author.id != self.bot.user.id:  # type: ignore[union-attr]
                continue
            for row in msg.components:
                for child in row.children:
                    if getattr(child, "custom_id", None) == START_VIEW_ID:
                        found = True
            if any(e.title == "New here? Verify to enter" for e in msg.embeds):
                found = True
            if found:
                break
        if not found:
            await channel.send(embed=setup_embed(), view=StartView())
            log.info("auto-setup: posted Start Verification embed in #%s", channel.name)
        # DM existing unverified members who have no active verification.
        if cfg.unverified_role_id:
            role = guild.get_role(cfg.unverified_role_id)
            if role is not None:
                for member in guild.members:
                    if member.bot or role not in member.roles:
                        continue
                    try:
                        if await self.bot.repo.get_active_by_user(member.id, guild.id):
                            continue
                        verification = await self.bot.repo.get_or_create_active(member.id, guild.id)
                        sent = await common.send_dm(
                            self.bot, member.id, embed=instructions_embed(),
                            view=TalkToAdminView(self.bot, verification.id, member.id),
                        )
                        await common.audit(self.bot, verification.id, "bot", "auto_dm_on_startup", {"sent": sent})
                    except Exception as exc:  # one bad member must not stop the rest
                        log.warning("auto-setup DM failed for %s: %s", member.id, exc)

    @commands.command(name="setup")
    async def setup_cmd(self, ctx: commands.Context) -> None:
        if ctx.guild is None or not common.is_admin(ctx.author, self.bot):
            await ctx.reply("Admins only, in a server channel.")
            return
        applied, failed = await self._enforce_unverified_lockout(ctx.guild, ctx.channel)
        if applied:
            await ctx.send(
                f"🔒 Unverified lockout applied to {applied} channel(s)"
                + (f" ({failed} failed — check bot Manage Channels permission)." if failed else ".")
            )
        await ctx.send(embed=setup_embed(), view=StartView())

    # -- join -------------------------------------------------------------
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        cfg = self.bot.config
        if cfg.guild_id and member.guild.id != cfg.guild_id:
            return
        verification = await self.bot.repo.get_or_create_active(member.id, member.guild.id)
        if cfg.unverified_role_id:
            role = member.guild.get_role(cfg.unverified_role_id)
            if role is not None:
                try:
                    await member.add_roles(role, reason="Alpha verification pending")
                except discord.HTTPException as exc:
                    log.warning("could not assign unverified role to %s: %s", member.id, exc)
        sent = await common.send_dm(
            self.bot, member.id, embed=instructions_embed(),
            view=TalkToAdminView(self.bot, verification.id, member.id),
        )
        if not sent:
            log.info("DM failed for %s; they can use #verify-here button", member.id)
        await common.audit(self.bot, verification.id, "bot", "member_joined_pending")

    # -- upload intake ------------------------------------------------------
    def _context_verification(self, message: discord.Message) -> Verification | None:
        # Filled in async path; sync helper kept for readability of intent.
        return None

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.webhook_id:
            return
        cfg = self.bot.config
        is_dm = isinstance(message.channel, discord.DMChannel)
        is_thread = isinstance(message.channel, discord.Thread)
        if not (is_dm or is_thread):
            return
        if not message.attachments:
            return
        attachment = next(
            (a for a in message.attachments
             if (a.content_type or "").startswith("image/") or Path(a.filename).suffix.lower() in IMAGE_SUFFIXES),
            None,
        )
        if attachment is None:
            return
        guild_id = message.guild.id if message.guild else cfg.guild_id
        verification = await self.bot.repo.get_active_by_user(message.author.id, guild_id)
        if verification is None and is_dm:
            verification = await self.bot.repo.get_or_create_active(message.author.id, guild_id)
        if verification is None:
            return
        if is_thread:
            await self.bot.repo.update(verification.id, thread_id=message.channel.id)
        if verification.state not in (st.AWAITING_SAI,):
            return
        if attachment.size and attachment.size > MAX_ATTACHMENT_BYTES:
            await message.channel.send("That file is too large (max 12 MB). Please send a smaller photo.")
            return
        await self._process_upload(message, attachment, verification)

    async def _process_upload(self, message: discord.Message, attachment: discord.Attachment,
                              verification: Verification) -> None:
        bot = self.bot
        cfg = bot.config
        vid = verification.id
        try:
            data = await attachment.read()
        except discord.HTTPException:
            await message.channel.send("I couldn't download that file. Please try sending it again.")
            return
        if len(data) > MAX_ATTACHMENT_BYTES:
            await message.channel.send("That file is too large (max 12 MB). Please send a smaller photo.")
            return
        suffix = Path(attachment.filename).suffix.lower()
        if suffix not in IMAGE_SUFFIXES:
            suffix = ".jpg"
        dest_dir = cfg.uploads_dir / vid
        dest_dir.mkdir(parents=True, exist_ok=True)
        path = dest_dir / f"{uuid.uuid4().hex}{suffix}"
        path.write_bytes(data)

        moved = await bot.repo.transition(vid, st.AWAITING_SAI, st.OCR_PROCESSING,
                                          upload_attempts=verification.upload_attempts + 1)
        if not moved:
            path.unlink(missing_ok=True)
            return
        await message.channel.send("Received — reading your SAI now…")
        try:
            analysis = await asyncio.to_thread(analyze_sai, path, cfg)
        except Exception as exc:  # OCR engine exploded; never lose the student
            log.exception("OCR failed for %s", vid)
            await bot.repo.update(vid, state=st.AWAITING_SAI, image_path="")
            path.unlink(missing_ok=True)
            await common.audit(bot, vid, "bot", "ocr_error", {"error": str(exc)[:300]})
            await message.channel.send(
                "Something went wrong while reading that photo. Please send it again, "
                "or press **Talk to an admin** below.",
                view=TalkToAdminView(bot, vid, message.author.id),
            )
            return

        extracted = analysis.extracted
        fields = {
            "student_name": extracted.fields.get("student_name", ""),
            "student_number": normalize_student_number(extracted.fields.get("student_number", "")),
            "school_email": normalize_email(extracted.fields.get("school_email", "")),
            "program": extracted.fields.get("program", ""),
            "school_year_term": extracted.fields.get("school_year_term", ""),
            "branch": extracted.fields.get("branch", ""),
        }
        route = analysis.route
        reasons = list(analysis.reasons)
        if not branch_allowed(fields["branch"], cfg.allowed_branches):
            reasons.append("branch_not_allowed")
            if route == "standard":
                route = "assisted"

        delete_at = iso_after(days=cfg.image_retention_days)
        if route == "unusable":
            retakes = verification.retake_attempts + 1
            if retakes >= cfg.max_retake_attempts:
                # Escalate instead of looping forever: a human takes over with the photo.
                route = "assisted"
                await bot.repo.update(
                    vid, state=st.AWAITING_REVIEW, retake_attempts=retakes, **fields,
                    ocr_confidence=extracted.confidences, image_route=route, image_path=str(path),
                    image_delete_at=delete_at,
                )
                await common.audit(bot, vid, "bot", "image_escalated_to_admin",
                                   {"reasons": reasons, "engine": extracted.engine})
                from .review import create_review_post
                await create_review_post(bot, vid, path)
                await message.channel.send(
                    "I've passed your photo to an admin for manual help — they'll assist you here. "
                    "Please stand by."
                )
                return
            # Auto-bounce: delete the bad photo immediately, keep only audit metadata.
            path.unlink(missing_ok=True)
            await bot.repo.update(vid, state=st.AWAITING_SAI, retake_attempts=retakes,
                                  image_path="", image_delete_at="")
            await common.audit(bot, vid, "bot", "image_auto_bounced",
                               {"reasons": reasons, "codes": analysis.feedback_codes,
                                "engine": extracted.engine, "variant": extracted.variant})
            embed = discord.Embed(
                title="That photo needs a retake",
                description="\n\n".join(decision_text for decision_text in analysis_feedback(analysis.feedback_codes)),
                color=discord.Color.orange(),
            )
            embed.set_footer(text=f"Attempt {retakes} of {cfg.max_retake_attempts} guided retakes.")
            common.make_guide_image(cfg.guide_image_path)
            await message.channel.send(
                embed=embed,
                file=discord.File(str(cfg.guide_image_path), filename="sai_photo_guide.png"),
                view=TalkToAdminView(bot, vid, message.author.id),
            )
            return

        # standard / assisted → admin review
        await bot.repo.update(
            vid, state=st.AWAITING_REVIEW, **fields,
            ocr_confidence=extracted.confidences, image_route=route, image_path=str(path),
            image_delete_at=delete_at,
        )
        await common.audit(bot, vid, "bot", "ocr_complete",
                           {"route": route, "reasons": reasons, "engine": extracted.engine,
                            "variant": extracted.variant, "labels": sorted(extracted.labels_found)})
        from .review import create_review_post
        await create_review_post(bot, vid, path)
        await message.channel.send(
            "Thanks! Your SAI is with an admin for review. We'll message you here once "
            "it's approved — next step is a code sent to your school Teams account."
        )


def analysis_feedback(codes: list[str]) -> list[str]:
    return [FEEDBACK.get(code, FEEDBACK["UNREADABLE"]) for code in codes] or [FEEDBACK["UNREADABLE"]]


async def setup(bot: AlphaBot) -> None:
    await bot.add_cog(Onboarding(bot))
