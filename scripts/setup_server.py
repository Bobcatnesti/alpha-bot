#!/usr/bin/env python3
"""One-command Discord server provisioning for Alpha Bot.

Creates/finds the two custom roles (Unverified, Verified) and the channels
(#verify-here, #admin-reviews, #admin-code-tasks, #audit-log), applies the
Unverified lockout overwrites (deny view/send/read/connect everywhere except
#verify-here where send is denied), and writes the IDs into .env (token and
other existing values preserved). Idempotent: safe to re-run.

Requires the bot to already be invited to the guild with Manage Roles +
Manage Channels. Usage:

    uv run --extra rapid python scripts/setup_server.py

Channel overwrites: administrators (Discord Administrator permission — the
server owner) bypass overwrites by design, so admin channels need no
explicit admin allow; there is deliberately no Admin role.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import discord  # noqa: E402

from alpha_bot.config import load_config  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]


def write_env_ids(updates: dict[str, str]) -> None:
    env_path = REPO_ROOT / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in updates:
            out.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out.append(line)
    for key, value in updates.items():
        if key not in seen:
            out.append(f"{key}={value}")
    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")


async def main() -> int:
    cfg = load_config()
    if not cfg.token:
        print("DISCORD_TOKEN is empty — fill .env first (see README).", file=sys.stderr)
        return 2
    if not cfg.guild_id:
        print("GUILD_ID is empty — set it in .env first.", file=sys.stderr)
        return 2

    intents = discord.Intents.default()
    client = discord.Client(intents=intents)

    async def on_ready() -> None:
        try:
            guild = client.get_guild(cfg.guild_id) or await client.fetch_guild(cfg.guild_id)
            me = guild.me
            assert me is not None
            everyone = guild.default_role

            def find_role(name: str) -> discord.Role | None:
                return next((r for r in guild.roles if r.name == name), None)

            unverified = find_role("Unverified") or await guild.create_role(
                "Unverified", permissions=discord.Permissions.none(),
                colour=discord.Color.dark_grey(), reason="Alpha Bot setup",
            )
            verified_perms = discord.Permissions(
                view_channel=True, send_messages=True, read_message_history=True,
                connect=True, add_reactions=True, embed_links=True,
            )
            verified = find_role("Verified") or await guild.create_role(
                "Verified", permissions=verified_perms,
                colour=discord.Color.green(), reason="Alpha Bot setup",
            )
            print(f"roles: Unverified={unverified.id} Verified={verified.id}")

            deny_all = discord.PermissionOverwrite(
                view_channel=False, send_messages=False, read_message_history=False, connect=False)
            bot_allow = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                embed_links=True, manage_messages=True)
            verified_allow = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, connect=True)

            async def find_channel(name: str) -> discord.TextChannel | None:
                return next((c for c in guild.text_channels if c.name == name), None)

            async def ensure_channel(name: str, overwrites: dict, topic: str = "") -> discord.TextChannel:
                ch = await find_channel(name)
                if ch is None:
                    ch = await guild.create_text_channel(
                        name, overwrites=overwrites, topic=topic, reason="Alpha Bot setup")
                    print(f"created #{name} ({ch.id})")
                return ch

            verify_ch = await ensure_channel(
                "verify-here",
                {everyone: discord.PermissionOverwrite(view_channel=True, send_messages=False),
                 unverified: discord.PermissionOverwrite(view_channel=True, send_messages=False,
                                                         read_message_history=True),
                 verified: verified_allow, me: bot_allow},
                topic="Alpha Bot verification start",
            )
            review_ch = await ensure_channel(
                "admin-reviews",
                {everyone: deny_all, verified: deny_all, me: bot_allow},
                topic="Alpha Bot SAI reviews (admins only)",
            )
            task_ch = await ensure_channel(
                "admin-code-tasks",
                {everyone: deny_all, verified: deny_all, me: bot_allow},
                topic="Alpha Bot Teams code tasks (admins only)",
            )
            audit_ch = await ensure_channel(
                "audit-log",
                {everyone: deny_all, verified: deny_all, me: bot_allow},
                topic="Alpha Bot audit log (admins only)",
            )

            # Lockout on every other channel (idempotent overwrites).
            managed_ids = {verify_ch.id, review_ch.id, task_ch.id, audit_ch.id}
            applied = 0
            for channel in guild.channels:
                if channel.id in managed_ids or not isinstance(
                    channel, (discord.TextChannel, discord.VoiceChannel)
                ):
                    continue
                try:
                    await channel.set_permissions(unverified, overwrite=deny_all, reason="Alpha unverified lockout")
                    await channel.set_permissions(verified, overwrite=verified_allow, reason="Alpha verified access")
                    applied += 1
                except discord.HTTPException as exc:
                    print(f"warning: lockout failed for #{channel.name}: {exc}", file=sys.stderr)
            print(f"lockout overwrites applied to {applied} other channel(s)")

            write_env_ids({
                "GUILD_ID": str(guild.id),
                "UNVERIFIED_ROLE_ID": str(unverified.id),
                "VERIFIED_ROLE_ID": str(verified.id),
                "VERIFY_CHANNEL_ID": str(verify_ch.id),
                "REVIEW_CHANNEL_ID": str(review_ch.id),
                "TASK_CHANNEL_ID": str(task_ch.id),
                "AUDIT_CHANNEL_ID": str(audit_ch.id),
            })
            print(".env updated with guild/role/channel IDs (token preserved).")
        finally:
            await client.close()

    client.event(on_ready)
    await client.start(cfg.token)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
