"""Admin review: approve / edit / reject OCR results from the SAI photo."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

import discord

from .. import state as st
from ..ocr.validate import is_email_valid, normalize_email, normalize_student_number
from ..repo import Verification, now_iso
from . import common, forum

if TYPE_CHECKING:
    from ..main import AlphaBot

log = logging.getLogger(__name__)

FIELD_LABELS = [
    ("student_name", "Student Name"),
    ("student_number", "Student Number"),
    ("school_email", "MS Office Email"),
    ("program", "Program / Year"),
    ("school_year_term", "School Year & Term"),
    ("branch", "Branch"),
]

REJECT_PRESETS = {
    "BLURRY": "We couldn't read your photo because it's blurry. Please retake it closer and in focus.",
    "CROPPED": "The top of your invoice is cut off in the photo. Please include the header and top fields.",
    "WRONG_DOCUMENT": "That doesn't look like a Student Assessment Invoice. Please send a photo of the invoice paper.",
    "RECEIPT_COVERING": "The stapled receipt covers the top fields. Please flip/fold it over behind the page (don't remove the staple) so the name, number, and email lines are visible.",
    "GLARE": "There's too much glare/shadow to read. Please retake in even light.",
    "UNREADABLE": "We couldn't read your photo. Please retake it following the photo guide.",
}


def _flag(conf: float, present: bool) -> str:
    if not present:
        return "🔴 missing"
    if conf >= 70:
        return "🟢"
    if conf >= 45:
        return "🟡"
    return "🔴"


def build_review_embed(verification: Verification, duplicates: list[Verification] | None = None,
                       decided: str | None = None) -> discord.Embed:
    route_emoji = {"standard": "🟢 STANDARD", "assisted": "🟡 ADMIN-ASSISTED"}.get(
        verification.image_route or "", ""
    )
    title = f"SAI Review {verification.id} {route_emoji}".strip()
    embed = discord.Embed(title=title, color=discord.Color.blurple())
    embed.set_author(name=f"{verification.discord_user_id}", icon_url=None)
    lines = []
    values = {
        "student_name": verification.student_name,
        "student_number": verification.student_number,
        "school_email": verification.school_email,
        "program": verification.program,
        "school_year_term": verification.school_year_term,
        "branch": verification.branch,
    }
    conf = verification.ocr_confidence or {}
    for key, label in FIELD_LABELS:
        value = values[key] or "—"
        if verification.edited_by_admin:
            marker = "✏️"
        else:
            marker = _flag(conf.get(key, 0.0), bool(values[key]))
        lines.append(f"**{label}:** {marker} `{value}`")
    embed.description = "\n".join(lines)
    if duplicates:
        warn = "\n".join(
            f"⚠️ Possible duplicate: `{d.id}` (user {d.discord_user_id}, state `{d.state}`)"
            for d in duplicates
        )
        embed.add_field(name="Duplicates", value=warn, inline=False)
    if verification.image_route == "assisted":
        embed.add_field(name="Note", value="OCR struggled with this photo — please read the image and fix fields with **Edit** if needed.", inline=False)
    if decided:
        embed.set_footer(text=decided)
    return embed


async def create_review_post(bot: AlphaBot, vid: str, image_path: Path) -> discord.Message | discord.Thread | None:
    verification = await bot.repo.get_verification(vid)
    if verification is None:
        return None
    duplicates = await bot.repo.find_duplicates(
        vid, verification.student_number, verification.school_email
    )
    embed = build_review_embed(verification, duplicates)
    member_ref = f"<@{verification.discord_user_id}>"
    view = ReviewView(bot, vid)
    # Primary surface: admin forum post (review + later code task in one thread).
    if bot.config.forum_channel_id and not verification.forum_thread_id:
        embed.set_image(url="attachment://sai.jpg")
        thread = await forum.create_forum_review_post(
            bot, verification, embed,
            discord.File(str(image_path), filename="sai.jpg"), view,
        )
        if thread is not None:
            await bot.repo.update(vid, review_channel_id=thread.id, review_message_id=thread.id)
            return thread
    channel_id = bot.config.review_channel_id or bot.config.audit_channel_id
    channel = bot.get_channel(channel_id) if channel_id else None
    if channel is None and channel_id:
        try:
            channel = await bot.fetch_channel(channel_id)
        except discord.HTTPException:
            channel = None
    if not isinstance(channel, discord.TextChannel):
        log.error("review channel not configured/found (id=%s) for %s", channel_id, vid)
        return None
    file = discord.File(str(image_path), filename="sai.jpg")
    try:
        message = await channel.send(content=f"Review requested for {member_ref}", embed=embed, file=file, view=view)
    except discord.HTTPException as exc:
        log.exception("could not post review for %s: %s", vid, exc)
        return None
    embed.set_image(url=message.attachments[0].url if message.attachments else None)
    try:
        await message.edit(embed=embed)
    except discord.HTTPException:
        pass
    await bot.repo.update(vid, review_channel_id=channel.id, review_message_id=message.id)
    return message


async def _stamp_review(bot: AlphaBot, verification: Verification, text: str) -> None:
    if not verification.review_message_id:
        return
    channel = bot.get_channel(verification.review_channel_id or bot.config.review_channel_id)
    if isinstance(channel, (discord.TextChannel, discord.Thread)):
        try:
            message = await channel.fetch_message(verification.review_message_id)
            embed = build_review_embed(verification, decided=text)
            await message.edit(embed=embed, view=None)
        except discord.HTTPException:
            pass


class ReviewEditModal(discord.ui.Modal, title="Edit extracted fields"):
    student_name = discord.ui.TextInput(label="Student Name", max_length=100)
    student_number = discord.ui.TextInput(label="Student Number", max_length=45)
    school_email = discord.ui.TextInput(label="MS Office Email", max_length=120)
    program = discord.ui.TextInput(label="Program / Year Level", max_length=80)
    school_year_term = discord.ui.TextInput(label="School Year & Term", max_length=80)
    branch = discord.ui.TextInput(label="Branch", required=False, max_length=80)

    def __init__(self, bot: AlphaBot, vid: str, verification: Verification):
        super().__init__()
        self.bot = bot
        self.vid = vid
        self.student_name.default = verification.student_name or None
        self.student_number.default = verification.student_number or None
        self.school_email.default = verification.school_email or None
        self.program.default = verification.program or None
        self.school_year_term.default = verification.school_year_term or None
        self.branch.default = verification.branch or None

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not common.is_admin(interaction.user, self.bot):
            await interaction.response.send_message("Admins only.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await self.bot.repo.update(
            self.vid,
            student_name=self.student_name.value.strip(),
            student_number=normalize_student_number(self.student_number.value),
            school_email=normalize_email(self.school_email.value),
            program=self.program.value.strip(),
            school_year_term=self.school_year_term.value.strip(),
            branch=self.branch.value.strip(),
            edited_by_admin=True,
        )
        await common.audit(self.bot, self.vid, "admin", "fields_edited", {"by": interaction.user.id})
        verification = await self.bot.repo.get_verification(self.vid)
        if verification is not None and verification.review_message_id:
            channel = self.bot.get_channel(verification.review_channel_id or self.bot.config.review_channel_id)
            if isinstance(channel, discord.TextChannel):
                try:
                    message = await channel.fetch_message(verification.review_message_id)
                    dupes = await self.bot.repo.find_duplicates(
                        self.vid, verification.student_number, verification.school_email
                    )
                    await message.edit(embed=build_review_embed(verification, dupes), view=ReviewView(self.bot, self.vid))
                except discord.HTTPException:
                    pass
        await interaction.followup.send("Fields updated. Use **Approve** when ready.", ephemeral=True)


class RejectModal(discord.ui.Modal, title="Reject — reason sent to the student"):
    reason = discord.ui.TextInput(
        label="Reason code or text",
        placeholder="BLURRY / CROPPED / WRONG_DOCUMENT / RECEIPT_COVERING / GLARE / UNREADABLE — or your own words",
        style=discord.TextStyle.paragraph,
        max_length=500,
    )

    def __init__(self, bot: AlphaBot, vid: str):
        super().__init__()
        self.bot = bot
        self.vid = vid

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not common.is_admin(interaction.user, self.bot):
            await interaction.response.send_message("Admins only.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        raw = self.reason.value.strip()
        code = raw.split()[0].strip(":").upper() if raw.split() else ""
        friendly = REJECT_PRESETS.get(code, raw)
        moved = await self.bot.repo.transition(
            self.vid, st.AWAITING_REVIEW, st.REJECTED,
            rejection_reason=friendly, reviewed_by=interaction.user.id, reviewed_at=now_iso(),
        )
        if not moved:
            await interaction.followup.send("This review is no longer pending.", ephemeral=True)
            return
        await common.audit(self.bot, self.vid, "admin", "rejected", {"reason": friendly})
        verification = await self.bot.repo.get_verification(self.vid)
        if verification is not None:
            await _stamp_review(self.bot, verification, f"Rejected by {interaction.user} — {friendly[:120]}")
            await common.send_dm(
                self.bot, verification.discord_user_id,
                embed=discord.Embed(
                    title="Verification photo needs fixing",
                    description=f"{friendly}\n\nPlease send a new photo here when ready.",
                    color=discord.Color.orange(),
                ),
            )
        await forum.set_forum_stage(self.bot, verification, "rejected")
        await interaction.followup.send("Rejected — the student has been notified.", ephemeral=True)


class ReviewView(discord.ui.View):
    def __init__(self, bot: AlphaBot, vid: str):
        super().__init__(timeout=None)
        self.bot = bot
        self.vid = vid
        self.approve.custom_id = f"alpha:review:{vid}:approve"
        self.edit.custom_id = f"alpha:review:{vid}:edit"
        self.reject.custom_id = f"alpha:review:{vid}:reject"

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if not common.is_admin(interaction.user, self.bot):
            await interaction.response.send_message("Admins only.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success, emoji="✅")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        verification = await self.bot.repo.get_verification(self.vid)
        if verification is None or verification.state != st.AWAITING_REVIEW:
            await interaction.followup.send("This review is no longer pending.", ephemeral=True)
            return
        missing = [k for k in ("student_name", "student_number", "school_email")
                   if not getattr(verification, k)]
        if missing:
            await interaction.followup.send(
                f"Missing required fields: {', '.join(missing)}. Use **Edit** first.", ephemeral=True
            )
            return
        if not is_email_valid(verification.school_email, self.bot.config.domain_whitelist):
            await interaction.followup.send(
                "School email isn't on the allowed domains. Fix it with **Edit**, or Reject.", ephemeral=True
            )
            return
        moved = await self.bot.repo.transition(
            self.vid, st.AWAITING_REVIEW, st.APPROVED_AWAITING_CODE_TASK,
            reviewed_by=interaction.user.id, reviewed_at=now_iso(),
        )
        if not moved:
            await interaction.followup.send("This review is no longer pending.", ephemeral=True)
            return
        await common.audit(self.bot, self.vid, "admin", "approved", {"by": interaction.user.id})
        await _stamp_review(self.bot, verification, f"Approved by {interaction.user}")
        await forum.set_forum_stage(self.bot, verification, "approved")
        from .code_tasks import create_code_task
        await create_code_task(self.bot, self.vid, actor="admin")
        await interaction.followup.send("Approved! Code task created.", ephemeral=True)

    @discord.ui.button(label="Edit fields", style=discord.ButtonStyle.secondary, emoji="✏️")
    async def edit(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        verification = await self.bot.repo.get_verification(self.vid)
        if verification is None:
            await interaction.response.send_message("Review not found.", ephemeral=True)
            return
        await interaction.response.send_modal(ReviewEditModal(self.bot, self.vid, verification))

    @discord.ui.button(label="Reject", style=discord.ButtonStyle.danger, emoji="🚫")
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        await interaction.response.send_modal(RejectModal(self.bot, self.vid))
