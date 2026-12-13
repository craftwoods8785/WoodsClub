"""Falcon-style invite tracking for the Termux phone bot.

Invite attribution requires the bot to have Manage Server (Manage Guild)
permission so it can read the server's invite list.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import discord
from discord import app_commands

log = logging.getLogger("woodsclub.invites")
ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
INVITES_FILE = DATA_DIR / "phone_invites.json"
ACCOUNT_MIN_AGE = timedelta(days=30)

invite_data: dict = {"guilds": {}}
invite_cache: dict[int, dict[str, int]] = {}
guild_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)


def _load_data() -> dict:
    try:
        value = json.loads(INVITES_FILE.read_text(encoding="utf-8"))
        if isinstance(value, dict) and isinstance(value.get("guilds"), dict):
            return value
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return {"guilds": {}}


def _save_data() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp = INVITES_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(invite_data, indent=2), encoding="utf-8")
    temp.replace(INVITES_FILE)


def _guild_data(guild_id: int) -> dict:
    return invite_data.setdefault("guilds", {}).setdefault(
        str(guild_id), {"members": {}}
    )


def _stats_for(guild_id: int, inviter_id: int) -> dict[str, int]:
    members = _guild_data(guild_id).get("members", {})
    records = [
        row for row in members.values()
        if int(row.get("inviter_id") or 0) == int(inviter_id)
    ]
    valid = [row for row in records if not row.get("fake", False)]
    return {
        "invites": len(valid),
        "fake": sum(1 for row in records if row.get("fake", False)),
        "rejoin": sum(int(row.get("rejoins", 0)) for row in records),
        "left": sum(1 for row in valid if row.get("left", False)),
    }


async def _fetch_invites(guild: discord.Guild) -> dict[str, int] | None:
    try:
        invites = await guild.invites()
        return {invite.code: int(invite.uses or 0) for invite in invites}
    except discord.Forbidden:
        log.warning(
            "Invite tracking unavailable in %s (%s): grant WoodsClub Manage Server permission.",
            guild.name, guild.id,
        )
    except discord.HTTPException:
        log.exception("Could not fetch invites for guild %s", guild.id)
    return None


async def _prime_guild(guild: discord.Guild) -> None:
    current = await _fetch_invites(guild)
    if current is not None:
        invite_cache[guild.id] = current


async def _on_ready() -> None:
    for guild in list(_bot.guilds):
        await _prime_guild(guild)


async def _on_guild_join(guild: discord.Guild) -> None:
    await _prime_guild(guild)


async def _on_member_join(member: discord.Member) -> None:
    guild = member.guild
    async with guild_locks[guild.id]:
        members = _guild_data(guild.id).setdefault("members", {})
        existing = members.get(str(member.id))

        # A known member returning after leaving is always a rejoin; retain the
        # original inviter and original fake/valid classification.
        if existing is not None:
            if existing.get("left", False):
                existing["left"] = False
                existing["rejoins"] = int(existing.get("rejoins", 0)) + 1
                existing["last_joined_at"] = datetime.now(timezone.utc).isoformat()
                _save_data()
            return

        before = invite_cache.get(guild.id)
        after = await _fetch_invites(guild)
        if after is None:
            return
        used_invite = None
        if before is not None:
            increased = [
                code for code, uses in after.items()
                if uses > before.get(code, 0)
            ]
            if increased:
                # A single invite is normally consumed per join. If multiple
                # uses changed together, choose the largest increase.
                used_code = max(
                    increased,
                    key=lambda code: after[code] - before.get(code, 0),
                )
                try:
                    used_invite = await guild.invites()
                    used_invite = next(
                        (item for item in used_invite if item.code == used_code),
                        None,
                    )
                except (discord.Forbidden, discord.HTTPException):
                    used_invite = None
        invite_cache[guild.id] = after
        if used_invite is None or used_invite.inviter is None:
            log.info("Could not attribute join for member %s in guild %s", member.id, guild.id)
            return

        created_at = member.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        fake = datetime.now(timezone.utc) - created_at < ACCOUNT_MIN_AGE
        members[str(member.id)] = {
            "inviter_id": int(used_invite.inviter.id),
            "fake": bool(fake),
            "left": False,
            "rejoins": 0,
            "first_joined_at": datetime.now(timezone.utc).isoformat(),
            "last_joined_at": datetime.now(timezone.utc).isoformat(),
            "invite_code": used_invite.code,
        }
        _save_data()


async def _on_member_remove(member: discord.Member) -> None:
    async with guild_locks[member.guild.id]:
        record = _guild_data(member.guild.id).setdefault("members", {}).get(str(member.id))
        if record is not None:
            record["left"] = True
            record["left_at"] = datetime.now(timezone.utc).isoformat()
            _save_data()


async def invites_command(
    interaction: discord.Interaction, member: discord.Member | None = None
) -> None:
    if interaction.guild is None:
        return await interaction.response.send_message(
            "This command can only be used in a server.", ephemeral=True
        )
    target = member or interaction.user
    stats = _stats_for(interaction.guild.id, target.id)
    total = stats["invites"] + stats["fake"]
    embed = discord.Embed(
        title="✦  WOODSCLUB  •  INVITE TRACKER",
        description=(
            f"**{target.display_name}**'s invitation overview for **{interaction.guild.name}**.\\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        ),
        color=0xD4AF37,
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_author(
        name=f"{target.display_name} • Invite Report",
        icon_url=target.display_avatar.url,
    )
    embed.set_thumbnail(url=target.display_avatar.url)
    embed.add_field(
        name="✦  VALID INVITES",
        value=f"**{stats['invites']:,}**",
        inline=True,
    )
    embed.add_field(
        name="♻️  REJOINS",
        value=f"**{stats['rejoin']:,}**",
        inline=True,
    )
    embed.add_field(
        name="↗️  LEFT",
        value=f"**{stats['left']:,}**",
        inline=True,
    )
    embed.add_field(
        name="⚠️  FAKE",
        value=f"**{stats['fake']:,}**",
        inline=True,
    )
    embed.add_field(
        name="📊  TOTAL TRACKED",
        value=f"**{total:,}**",
        inline=True,
    )
    embed.add_field(
        name="🛡️  ACCOUNT FILTER",
        value="Accounts younger than **30 days** are classified as fake.",
        inline=True,
    )
    embed.set_footer(
        text="WOODСLUB  •  Invite records are server-specific",
        icon_url=interaction.client.user.display_avatar.url if interaction.client.user else discord.utils.MISSING,
    )
    await interaction.response.send_message(embed=embed)


async def invites_reset_command(
    interaction: discord.Interaction, member: discord.Member | None = None
) -> None:
    guild = interaction.guild
    if guild is None:
        return await interaction.response.send_message(
            "This command can only be used in a server.", ephemeral=True
        )
    target = member or interaction.user
    if member is not None:
        is_owner = interaction.user.id == guild.owner_id
        is_admin = (
            isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.administrator
        )
        if not (is_owner or is_admin):
            return await interaction.response.send_message(
                "❌ Only the server owner or an administrator can reset another member's invites.",
                ephemeral=True,
            )
    async with guild_locks[guild.id]:
        records = _guild_data(guild.id).setdefault("members", {})
        for member_id in [
            member_id for member_id, row in records.items()
            if int(row.get("inviter_id") or 0) == target.id
        ]:
            del records[member_id]
        _save_data()
    await interaction.response.send_message(
        f"✅ Reset **{target.display_name}**'s invite statistics in **{guild.name}**.",
        ephemeral=True,
    )


def register_invites(bot: discord.Client) -> None:
    global invite_data, _bot
    invite_data = _load_data()
    _bot = bot
    bot.add_listener(_on_ready, "on_ready")
    bot.add_listener(_on_guild_join, "on_guild_join")
    bot.add_listener(_on_member_join, "on_member_join")
    bot.add_listener(_on_member_remove, "on_member_remove")

    # Discord does not allow a slash-command group to have both an executable
    # bare command (/invites) and subcommands (/invites reset). Keep the
    # requested bare /invites command and expose reset as /invites-reset.
    bot.tree.add_command(
        app_commands.Command(
            name="invites",
            description="View your invite statistics or another member's",
            callback=invites_command,
        )
    )
    bot.tree.add_command(
        app_commands.Command(
            name="invites-reset",
            description="Reset your invites, or an administrator can reset another member",
            callback=invites_reset_command,
        )
    )
