import asyncio
import logging
import re
from datetime import date
import calendar

import discord
from discord import app_commands
from discord.ext import commands

from database.core import SessionLocal
from database.models import Birthday, ServerConfig

log = logging.getLogger("woodsclub.community")


def _counting_config(guild_id):
    with SessionLocal() as db:
        row = db.get(ServerConfig, int(guild_id))
        data = dict(row.custom_data or {}) if row else {}
        cfg = dict(data.get("counting") or {})
        return cfg


def _save_counting_config(guild_id, cfg):
    with SessionLocal() as db:
        row = db.get(ServerConfig, int(guild_id))
        if row is None:
            row = ServerConfig(guild_id=int(guild_id))
            db.add(row)
        data = dict(row.custom_data or {})
        data["counting"] = dict(cfg)
        row.custom_data = data
        db.commit()


def _save_birthday(guild_id, user_id, month, day):
    with SessionLocal() as db:
        db.merge(Birthday(guild_id=int(guild_id), user_id=int(user_id), month=int(month), day=int(day)))
        db.commit()


def _get_birthday(guild_id, user_id):
    with SessionLocal() as db:
        row = db.get(Birthday, (int(guild_id), int(user_id)))
        return (row.month, row.day) if row else None


def _remove_birthday(guild_id, user_id):
    with SessionLocal() as db:
        row = db.get(Birthday, (int(guild_id), int(user_id)))
        if not row:
            return False
        db.delete(row)
        db.commit()
        return True


class CountingCog(commands.Cog):
    counting = app_commands.Group(name="counting", description="Manage the server counting channel")

    def __init__(self, bot):
        self.bot = bot
        self._locks = {}
        self._configs = {}

    async def _get_config(self, guild_id, refresh=False):
        guild_id = int(guild_id)
        if refresh or guild_id not in self._configs:
            self._configs[guild_id] = await asyncio.to_thread(_counting_config, guild_id)
        return dict(self._configs[guild_id])

    async def _set_config(self, guild_id, cfg):
        guild_id = int(guild_id)
        await asyncio.to_thread(_save_counting_config, guild_id, cfg)
        self._configs[guild_id] = dict(cfg)

    def _lock(self, guild_id):
        return self._locks.setdefault(int(guild_id), asyncio.Lock())

    @counting.command(name="setup", description="Set the channel used for counting")
    @app_commands.describe(channel="The text channel dedicated to counting")
    @app_commands.checks.has_guild_permissions(manage_guild=True)
    async def counting_setup(self, interaction: discord.Interaction, channel: discord.TextChannel):
        me = interaction.guild.me
        perms = channel.permissions_for(me)
        if not (perms.view_channel and perms.send_messages and perms.read_message_history and perms.manage_messages and perms.add_reactions):
            return await interaction.response.send_message(
                "WoodsClub needs View Channel, Send Messages, Read Message History, Manage Messages and Add Reactions in that channel.",
                ephemeral=True,
            )
        cfg = await self._get_config(interaction.guild_id, refresh=True)
        cfg.update({"enabled": True, "channel_id": channel.id, "last_number": 0, "last_user_id": None})
        await self._set_config(interaction.guild_id, cfg)
        await interaction.response.send_message(
            f"✅ Counting is now active in {channel.mention}. Start with **1**. "
            "Each member must wait for another member to count before counting again.",
            ephemeral=True,
        )

    @counting.command(name="status", description="Show the counting channel and current number")
    async def counting_status(self, interaction: discord.Interaction):
        cfg = await asyncio.to_thread(_counting_config, interaction.guild_id)
        if not cfg.get("enabled"):
            return await interaction.response.send_message("Counting is not configured in this server.", ephemeral=True)
        channel = interaction.guild.get_channel(int(cfg.get("channel_id") or 0))
        await interaction.response.send_message(
            f"📊 Channel: {channel.mention if channel else 'Unavailable'}\n"
            f"Current number: **{int(cfg.get('last_number') or 0)}**",
            ephemeral=True,
        )

    @counting.command(name="disable", description="Disable the counting channel")
    @app_commands.checks.has_guild_permissions(manage_guild=True)
    async def counting_disable(self, interaction: discord.Interaction):
        cfg = await asyncio.to_thread(_counting_config, interaction.guild_id)
        cfg["enabled"] = False
        await asyncio.to_thread(_save_counting_config, interaction.guild_id, cfg)
        await interaction.response.send_message("✅ Counting has been disabled.", ephemeral=True)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return
        cfg = await self._get_config(message.guild.id)
        if not cfg.get("enabled") or int(cfg.get("channel_id") or 0) != message.channel.id:
            return

        async with self._lock(message.guild.id):
            # Re-read after acquiring the lock so concurrent messages cannot accept
            # the same number or the same user's turn.
            cfg = await self._get_config(message.guild.id)
            if not cfg.get("enabled") or int(cfg.get("channel_id") or 0) != message.channel.id:
                return
            expected = int(cfg.get("last_number") or 0) + 1
            previous_user = cfg.get("last_user_id")
            raw = message.content.strip()
            valid_number = raw.isdigit() and raw == str(expected)
            valid_turn = previous_user is None or int(previous_user) != message.author.id
            if not (valid_number and valid_turn):
                try:
                    await message.delete()
                except (discord.Forbidden, discord.NotFound, discord.HTTPException):
                    log.warning("Could not remove invalid counting message guild=%s channel=%s", message.guild.id, message.channel.id)
                return

            cfg["last_number"] = expected
            cfg["last_user_id"] = message.author.id
            await self._set_config(message.guild.id, cfg)
            try:
                await message.add_reaction("✅")
            except discord.HTTPException:
                log.warning("Could not react to accepted counting message guild=%s channel=%s", message.guild.id, message.channel.id)


async def setup(bot):
    await bot.add_cog(CountingCog(bot))
