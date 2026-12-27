"""Website-managed role automation and Join-to-Create voice rooms.

This cog is intentionally separate from bot.music: it does not touch Lavalink,
queues, the 24/7 player, or existing music commands.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

import discord
from discord.ext import commands, tasks

from database.core import SessionLocal
from database.models import AuditLog, PremiumUser, ServerConfig

log = logging.getLogger("woodsclub.role_music")


def _premium_active(user_id: int | None) -> bool | None:
    if not user_id:
        return False
    try:
        with SessionLocal() as db:
            row = db.get(PremiumUser, int(user_id))
            if not row or not row.expires_at:
                return False
            expires = row.expires_at
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            else:
                expires = expires.astimezone(timezone.utc)
            return expires > datetime.now(timezone.utc)
    except Exception:
        log.exception("Could not validate Premium for user %s", user_id)
        return None


def _read_custom(guild_id: int) -> dict[str, Any]:
    try:
        with SessionLocal() as db:
            row = db.get(ServerConfig, int(guild_id))
            return dict(row.custom_data or {}) if row else {}
    except Exception:
        log.exception("Could not read server settings for guild %s", guild_id)
        return {}


def _write_custom(guild_id: int, custom: dict[str, Any]) -> bool:
    try:
        with SessionLocal() as db:
            row = db.get(ServerConfig, int(guild_id))
            if row is None:
                row = ServerConfig(guild_id=int(guild_id))
                db.add(row)
            row.custom_data = custom
            db.commit()
        return True
    except Exception:
        log.exception("Could not persist WoodsClub automation settings for guild %s", guild_id)
        return False


def _update_music_channels(guild_id: int, active: list[dict[str, int]]) -> None:
    custom = _read_custom(guild_id)
    music = dict(custom.get("music_system") or {})
    music["active_channels"] = active
    custom["music_system"] = music
    _write_custom(guild_id, custom)


class RoleMusicCog(commands.Cog):
    """Applies website role rules and manages temporary private voice rooms."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._guild_locks: dict[int, asyncio.Lock] = {}
        self.premium_expiry_watch.start()
        self.temporary_role_watch.start()

    def cog_unload(self) -> None:
        self.premium_expiry_watch.cancel()
        self.temporary_role_watch.cancel()

    def _lock(self, guild_id: int) -> asyncio.Lock:
        return self._guild_locks.setdefault(int(guild_id), asyncio.Lock())

    async def _log_role(self, member: discord.Member, action: str, role_names: list[str]) -> None:
        custom = await asyncio.to_thread(_read_custom, member.guild.id)
        cfg = custom.get("role_management") or {}
        try:
            with SessionLocal() as db:
                db.add(AuditLog(
                    guild_id=member.guild.id,
                    actor_id=member.id,
                    action=f"role.{action}",
                    details=f"Roles: {', '.join(role_names)}",
                ))
                db.commit()
        except Exception:
            log.exception("Could not save role history for guild %s member %s", member.guild.id, member.id)
        if not cfg.get("logs_enabled") or not cfg.get("log_channel_id"):
            return
        channel = member.guild.get_channel(int(cfg["log_channel_id"]))
        if channel is None or not isinstance(channel, discord.TextChannel):
            return
        try:
            await channel.send(
                embed=discord.Embed(
                    title=f"Role {action}",
                    description=f"Member: {member.mention} ({member.id})\nRoles: {', '.join(role_names)[:900]}",
                    color=discord.Color.gold(),
                    timestamp=datetime.now(timezone.utc),
                )
            )
        except (discord.Forbidden, discord.HTTPException):
            log.warning("Could not send role log in guild %s", member.guild.id)

    async def _assign_roles(self, member: discord.Member, role_ids: list[Any], reason: str) -> list[str]:
        bot_member = member.guild.me
        if bot_member is None:
            return []
        assigned: list[discord.Role] = []
        for raw_id in role_ids:
            try:
                role = member.guild.get_role(int(raw_id))
            except (TypeError, ValueError):
                continue
            if not role or role.is_default() or role.managed or role >= bot_member.top_role:
                continue
            if role not in member.roles:
                assigned.append(role)
        if not assigned:
            return []
        try:
            await member.add_roles(*assigned, reason=reason)
            return [role.name for role in assigned]
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Role assignment failed guild=%s member=%s", member.guild.id, member.id)
            return []

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        custom = await asyncio.to_thread(_read_custom, member.guild.id)
        cfg = custom.get("role_management") or {}
        advanced = cfg.get("advanced") or {}
        if not member.bot and advanced.get("sync_enabled"):
            restore_map = custom.get("role_restore") or {}
            restore_ids = restore_map.get(str(member.id), [])
            restored = await self._assign_roles(
                member, restore_ids, "WoodsClub configured rejoin role synchronization"
            )
            if restored:
                await self._log_role(member, "restored", restored)

        join = cfg.get("join_roles") or {}
        key = "bot_role_ids" if member.bot else "member_role_ids"
        enabled_key = "bot_join_enabled" if member.bot else "member_join_enabled"
        if join.get(enabled_key):
            names = await self._assign_roles(member, join.get(key, []), "WoodsClub website join-role configuration")
            if names:
                await self._log_role(member, "assigned", names)

        # Independent automatic rules: booster, verified, account age and
        # membership-age are evaluated without touching the Levels subsystem.
        automatic = cfg.get("automatic") or {}
        role_ids: list[int] = []
        now = datetime.now(timezone.utc)
        if automatic.get("booster_enabled") and member.premium_since:
            role_ids.extend(automatic.get("booster_role_ids", []))
        if automatic.get("verification_enabled") and not member.pending:
            role_ids.extend(automatic.get("verification_role_ids", []))
        if automatic.get("account_age_enabled"):
            days = max(0, int(automatic.get("account_age_days", 30)))
            created = member.created_at
            if created and (now - created).days >= days:
                role_ids.extend(automatic.get("account_age_role_ids", []))
        # Membership age is handled by the periodic role watcher after the
        # configured number of days, rather than at join time.
        names = await self._assign_roles(member, role_ids, "WoodsClub website automatic-role rule")
        if names:
            await self._log_role(member, "assigned", names)

        # Invite milestones reward the inviter, not the newly joined member.
        if automatic.get("invite_enabled"):
            try:
                # Invite attribution runs in a parallel gateway listener.
                # Give it a moment to finish its invite-use comparison first.
                await asyncio.sleep(1.0)
                from bot.invites import _guild_data, _stats_for
                invite_record = _guild_data(member.guild.id).get("members", {}).get(str(member.id), {})
                inviter_id = int(invite_record.get("inviter_id") or 0)
                inviter = member.guild.get_member(inviter_id) if inviter_id else None
                if inviter:
                    invite_count = int(_stats_for(member.guild.id, inviter_id).get("invites", 0))
                    for milestone in automatic.get("invite_milestones", []):
                        if invite_count >= int(milestone.get("invites", 0)):
                            milestone_names = await self._assign_roles(
                                inviter, [milestone.get("role_id")],
                                f"WoodsClub invite milestone ({invite_count} valid invites)",
                            )
                            if milestone_names:
                                await self._log_role(inviter, "assigned", milestone_names)
            except Exception:
                log.exception("Invite-based role automation failed guild=%s member=%s", member.guild.id, member.id)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if member.bot:
            return
        custom = await asyncio.to_thread(_read_custom, member.guild.id)
        cfg = custom.get("role_management") or {}
        advanced = cfg.get("advanced") or {}
        if not advanced.get("sync_enabled"):
            return
        allowed = {str(x) for x in advanced.get("sync_role_ids", [])}
        role_ids = [
            str(role.id) for role in member.roles
            if str(role.id) in allowed and not role.is_default() and not role.managed
        ]
        if not role_ids:
            return
        restore = dict(custom.get("role_restore") or {})
        restore[str(member.id)] = role_ids
        custom["role_restore"] = restore
        await asyncio.to_thread(_write_custom, member.guild.id, custom)

    async def _remove_roles(self, member: discord.Member, role_ids: list[Any], reason: str) -> list[str]:
        bot_member = member.guild.me
        if bot_member is None:
            return []
        removed: list[discord.Role] = []
        for raw_id in role_ids:
            try:
                role = member.guild.get_role(int(raw_id))
            except (TypeError, ValueError):
                continue
            if role and not role.is_default() and not role.managed and role < bot_member.top_role and role in member.roles:
                removed.append(role)
        if not removed:
            return []
        try:
            await member.remove_roles(*removed, reason=reason)
            return [role.name for role in removed]
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Role removal failed guild=%s member=%s", member.guild.id, member.id)
            return []

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        custom = await asyncio.to_thread(_read_custom, after.guild.id)
        cfg = custom.get("role_management") or {}
        automatic = cfg.get("automatic") or {}

        if before.premium_since is None and after.premium_since is not None and automatic.get("booster_enabled"):
            names = await self._assign_roles(
                after, automatic.get("booster_role_ids", []),
                "WoodsClub booster role automation",
            )
            if names:
                await self._log_role(after, "assigned", names)
        elif before.premium_since is not None and after.premium_since is None and automatic.get("booster_enabled"):
            names = await self._remove_roles(
                after, automatic.get("booster_role_ids", []),
                "WoodsClub booster status ended",
            )
            if names:
                await self._log_role(after, "removed", names)

        if bool(before.pending) and not bool(after.pending) and automatic.get("verification_enabled"):
            names = await self._assign_roles(
                after, automatic.get("verification_role_ids", []),
                "WoodsClub membership screening completed",
            )
            if names:
                await self._log_role(after, "assigned", names)

    async def _toggle_self_role_button(
        self, interaction: discord.Interaction, guild_id: int, role_id: str
    ) -> None:
        if interaction.guild is None or interaction.guild.id != guild_id or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("This role button is not valid for this server.", ephemeral=True)
            return
        custom = await asyncio.to_thread(_read_custom, guild_id)
        cfg = custom.get("role_management") or {}
        self_roles = cfg.get("self_roles") or {}
        allowed = {str(x) for x in self_roles.get("role_ids", [])}
        if not self_roles.get("enabled") or role_id not in allowed:
            await interaction.response.send_message("This role is not currently available.", ephemeral=True)
            return
        member = interaction.user
        current = {str(role.id) for role in member.roles if str(role.id) in allowed}
        if role_id in current:
            await interaction.response.defer(ephemeral=True, thinking=True)
            changed = await self._remove_roles(member, [role_id], "WoodsClub self-role button")
            await interaction.followup.send(
                "Role removed." if changed else "The bot could not remove that role. Check its role hierarchy.",
                ephemeral=True,
            )
            if changed:
                await self._log_role(member, "removed", changed)
            return
        try:
            maximum = max(1, min(25, int(self_roles.get("limit", 5))))
        except (TypeError, ValueError):
            maximum = 5
        mode = self_roles.get("mode", "multiple")
        if mode == "multiple" and len(current) >= maximum:
            await interaction.response.send_message(f"You can select up to {maximum} roles.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        removed = []
        if mode == "exclusive" and current:
            removed = await self._remove_roles(member, list(current), "WoodsClub exclusive self-role button")
        added = await self._assign_roles(member, [role_id], "WoodsClub self-role button")
        if added or removed:
            await self._log_role(member, "updated", added + removed)
            await interaction.followup.send("Your role selection was updated.", ephemeral=True)
        else:
            await interaction.followup.send("The bot could not assign that role. Check its role hierarchy.", ephemeral=True)

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type is not discord.InteractionType.component:
            return
        data = interaction.data or {}
        custom_id = str(data.get("custom_id") or "")
        button_prefix = "woodsclub:selfrolebtn:"
        if custom_id.startswith(button_prefix):
            try:
                _, _, guild_id_text, role_id = custom_id.split(":", 3)
                await self._toggle_self_role_button(interaction, int(guild_id_text), role_id)
            except (ValueError, TypeError):
                if not interaction.response.is_done():
                    await interaction.response.send_message("Invalid role button.", ephemeral=True)
            return
        prefix = "woodsclub:selfroles:"
        if not custom_id.startswith(prefix):
            return
        try:
            configured_guild_id = int(custom_id[len(prefix):])
        except ValueError:
            return
        if interaction.guild is None or interaction.guild.id != configured_guild_id:
            await interaction.response.send_message("This role menu is not valid for this server.", ephemeral=True)
            return
        if not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Join the server before selecting roles.", ephemeral=True)
            return

        custom = await asyncio.to_thread(_read_custom, configured_guild_id)
        cfg = custom.get("role_management") or {}
        self_roles = cfg.get("self_roles") or {}
        if not self_roles.get("enabled"):
            await interaction.response.send_message("Self Roles are currently disabled by the server administrators.", ephemeral=True)
            return
        allowed = {str(x) for x in self_roles.get("role_ids", [])}
        selected = list(dict.fromkeys(str(x) for x in (data.get("values") or [])))
        if any(value not in allowed for value in selected):
            await interaction.response.send_message("One or more selected roles are not allowed.", ephemeral=True)
            return
        try:
            maximum = max(1, min(25, int(self_roles.get("limit", 5))))
        except (TypeError, ValueError):
            maximum = 5
        mode = self_roles.get("mode", "multiple")
        if len(selected) > maximum or (mode == "exclusive" and len(selected) > 1):
            await interaction.response.send_message("Your selection exceeds this server's role-selection limit.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        member = interaction.user
        current = {str(role.id) for role in member.roles if str(role.id) in allowed}
        remove_ids = sorted(current - set(selected))
        add_ids = sorted(set(selected) - current)
        removed = await self._remove_roles(member, remove_ids, "WoodsClub self-role menu selection")
        added = await self._assign_roles(member, add_ids, "WoodsClub self-role menu selection")
        if added or removed:
            await self._log_role(member, "updated", added + removed)
            await interaction.followup.send(
                f"Updated your roles. Added: {len(added)} · Removed: {len(removed)}.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "Your roles are already up to date, or the bot cannot manage one of the selected roles.",
                ephemeral=True,
            )

    async def _handle_reaction_role(self, payload: discord.RawReactionActionEvent, adding: bool) -> None:
        if not payload.guild_id or not payload.message_id or (self.bot.user and payload.user_id == self.bot.user.id):
            return
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        member = payload.member if adding else guild.get_member(payload.user_id)
        if member is None:
            try:
                member = await guild.fetch_member(payload.user_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return
        if member.bot:
            return
        custom = await asyncio.to_thread(_read_custom, guild.id)
        cfg = custom.get("role_management") or {}
        self_roles = cfg.get("self_roles") or {}
        if (
            not self_roles.get("enabled")
            or self_roles.get("presentation") != "reactions"
            or str(self_roles.get("panel_message_id") or "") != str(payload.message_id)
            or str(self_roles.get("channel_id") or "") != str(payload.channel_id)
        ):
            return
        emoji = str(payload.emoji)
        mapping = next(
            (item for item in self_roles.get("reaction_roles", []) if str(item.get("emoji")) == emoji),
            None,
        )
        if not mapping:
            return
        role_id = str(mapping.get("role_id"))
        if role_id not in {str(x) for x in self_roles.get("role_ids", [])}:
            return
        if adding:
            names = await self._assign_roles(member, [role_id], "WoodsClub reaction role added")
            if names:
                await self._log_role(member, "assigned", names)
        else:
            names = await self._remove_roles(member, [role_id], "WoodsClub reaction role removed")
            if names:
                await self._log_role(member, "removed", names)

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        await self._handle_reaction_role(payload, True)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent) -> None:
        await self._handle_reaction_role(payload, False)

    async def _premium_required(self, music: dict[str, Any]) -> bool:
        if not music.get("premium_required"):
            return False
        status = await asyncio.to_thread(_premium_active, music.get("manager_id"))
        # If the database is unavailable, fail closed for room creation but
        # let the expiry watcher retry without changing persisted settings.
        return status is not True

    async def _active_records(self, guild_id: int) -> tuple[dict[str, Any], list[dict[str, int]]]:
        custom = await asyncio.to_thread(_read_custom, guild_id)
        music = dict(custom.get("music_system") or {})
        active = []
        for item in music.get("active_channels", []):
            try:
                active.append({
                    "channel_id": int(item["channel_id"]),
                    "owner_id": int(item["owner_id"]),
                    "trigger_channel_id": int(item.get("trigger_channel_id", 0)),
                })
            except (KeyError, TypeError, ValueError):
                continue
        return music, active

    async def _remove_record(self, guild_id: int, channel_id: int) -> None:
        music, active = await self._active_records(guild_id)
        active = [x for x in active if x["channel_id"] != int(channel_id)]
        custom = await asyncio.to_thread(_read_custom, guild_id)
        music["active_channels"] = active
        custom["music_system"] = music
        await asyncio.to_thread(_write_custom, guild_id, custom)

    async def _create_room(self, member: discord.Member, trigger: discord.VoiceChannel, limit: int) -> None:
        guild = member.guild
        bot_member = guild.me
        if bot_member is None:
            return
        perms = trigger.permissions_for(bot_member)
        if not (perms.view_channel and perms.connect and perms.manage_channels and perms.move_members):
            log.error("Join-to-Create missing View Channel/Connect/Manage Channels/Move Members in guild %s", guild.id)
            return

        overwrites: dict[Any, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False, connect=False),
            member: discord.PermissionOverwrite(
                view_channel=True, connect=True, manage_channels=True
            ),
            bot_member: discord.PermissionOverwrite(
                view_channel=True, connect=True, manage_channels=True, move_members=True
            ),
        }
        name = f"{member.display_name}'s Room"[:100]
        try:
            channel = await guild.create_voice_channel(
                name=name,
                category=trigger.category,
                user_limit=max(0, min(99, int(limit))),
                overwrites=overwrites,
                reason=f"Join-to-Create room for {member} ({member.id})",
            )
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Could not create Join-to-Create room guild=%s owner=%s", guild.id, member.id)
            return

        music, active = await self._active_records(guild.id)
        active.append({
            "channel_id": channel.id,
            "owner_id": member.id,
            "trigger_channel_id": trigger.id,
        })
        custom = await asyncio.to_thread(_read_custom, guild.id)
        music["active_channels"] = active
        custom["music_system"] = music
        persisted = await asyncio.to_thread(_write_custom, guild.id, custom)
        if not persisted:
            try:
                await channel.delete(reason="Join-to-Create tracking could not be saved")
            except discord.HTTPException:
                log.exception("Could not roll back untracked Join-to-Create channel %s", channel.id)
            return

        try:
            await member.move_to(channel, reason="WoodsClub Join-to-Create")
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Could not move owner into created room guild=%s owner=%s", guild.id, member.id)
            try:
                await channel.delete(reason="Join-to-Create move failed")
            except discord.HTTPException:
                pass
            await self._remove_record(guild.id, channel.id)

    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        if member.bot:
            return
        guild_id = member.guild.id
        async with self._lock(guild_id):
            music, active = await self._active_records(guild_id)

            # The owner leaving always deletes their room, even when other
            # members are still connected. This is the requested behaviour.
            if before.channel:
                owned = next(
                    (x for x in active if x["channel_id"] == before.channel.id and x["owner_id"] == member.id),
                    None,
                )
                if owned and (after.channel is None or after.channel.id != before.channel.id):
                    deleted = False
                    try:
                        await before.channel.delete(reason="Join-to-Create owner left")
                        deleted = True
                    except discord.NotFound:
                        deleted = True
                    except (discord.Forbidden, discord.HTTPException):
                        log.exception("Could not delete owner room guild=%s channel=%s", guild_id, before.channel.id)
                    if deleted:
                        await self._remove_record(guild_id, before.channel.id)
                        active = [x for x in active if x["channel_id"] != before.channel.id]
                    else:
                        return

            if not after.channel:
                return
            triggers = music.get("trigger_channels") or []
            if not music.get("enabled") or await self._premium_required(music):
                return
            trigger_cfg = next(
                (x for x in triggers if int(x.get("channel_id", 0)) == after.channel.id),
                None,
            )
            if not trigger_cfg or (before.channel and before.channel.id == after.channel.id):
                return
            if any(x["owner_id"] == member.id for x in active):
                return
            await self._create_room(member, after.channel, int(trigger_cfg.get("max_members", 0) or 0))

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        # Reconcile persisted rooms after reconnect/restart. Keep rooms whose
        # owner is still inside; remove stale or orphaned channels.
        for guild in list(self.bot.guilds):
            music, active = await self._active_records(guild.id)
            changed = False
            remaining = []
            for record in active:
                channel = guild.get_channel(record["channel_id"])
                owner = guild.get_member(record["owner_id"])
                if channel is None:
                    changed = True
                    continue
                if owner is None:
                    # A cache miss is not proof that the owner left. Do not
                    # delete a room unless the gateway cache confirms absence
                    # from voice; this avoids deleting an occupied room after
                    # a restart before member states have populated.
                    remaining.append(record)
                    continue
                if getattr(owner.voice, "channel", None) and owner.voice.channel.id == channel.id:
                    remaining.append(record)
                    continue
                try:
                    await channel.delete(reason="WoodsClub Join-to-Create restart cleanup")
                except discord.NotFound:
                    pass
                except (discord.Forbidden, discord.HTTPException):
                    log.exception("Could not clean stale Join-to-Create room %s", record["channel_id"])
                    remaining.append(record)
                    continue
                changed = True
            if changed:
                custom = await asyncio.to_thread(_read_custom, guild.id)
                music["active_channels"] = remaining
                custom["music_system"] = music
                await asyncio.to_thread(_write_custom, guild.id, custom)

    @tasks.loop(minutes=1)
    async def premium_expiry_watch(self) -> None:
        for guild in list(self.bot.guilds):
            custom = await asyncio.to_thread(_read_custom, guild.id)
            music = dict(custom.get("music_system") or {})
            if not music.get("enabled") or not music.get("premium_required"):
                continue
            active = await asyncio.to_thread(_premium_active, music.get("manager_id"))
            if active is False:
                music["enabled"] = False
                custom["music_system"] = music
                await asyncio.to_thread(_write_custom, guild.id, custom)
                log.info("Join-to-Create disabled after Premium expiry guild=%s", guild.id)

    @premium_expiry_watch.before_loop
    async def before_premium_expiry_watch(self) -> None:
        await self.bot.wait_until_ready()

    @tasks.loop(minutes=5)
    async def temporary_role_watch(self) -> None:
        now = datetime.now(timezone.utc)
        for guild in list(self.bot.guilds):
            custom = await asyncio.to_thread(_read_custom, guild.id)
            cfg = dict(custom.get("role_management") or {})
            temporary_enabled = bool((cfg.get("temporary") or {}).get("enabled"))
            assignments = list(cfg.get("temporary_assignments") or []) if temporary_enabled else []
            keep = []
            automatic = cfg.get("automatic") or {}
            if automatic.get("membership_age_enabled") and automatic.get("membership_age_role_ids"):
                try:
                    age_days = max(1, int(automatic.get("membership_age_days", 7)))
                except (TypeError, ValueError):
                    age_days = 7
                for member in list(guild.members):
                    joined_at = member.joined_at
                    if joined_at is None:
                        continue
                    if joined_at.tzinfo is None:
                        joined_at = joined_at.replace(tzinfo=timezone.utc)
                    if (now - joined_at).days >= age_days:
                        names = await self._assign_roles(
                            member, automatic.get("membership_age_role_ids", []),
                            "WoodsClub server membership-age milestone",
                        )
                        if names:
                            await self._log_role(member, "assigned", names)

            changed = False
            for item in assignments:
                try:
                    expires = datetime.fromisoformat(str(item["expires_at"]))
                    if expires.tzinfo is None:
                        expires = expires.replace(tzinfo=timezone.utc)
                    member = guild.get_member(int(item["member_id"]))
                    role = guild.get_role(int(item["role_id"]))
                except (KeyError, TypeError, ValueError):
                    changed = True
                    continue
                if expires > now:
                    keep.append(item)
                    continue
                if member and role and role in member.roles:
                    try:
                        await member.remove_roles(role, reason="WoodsClub temporary role expired")
                        await self._log_role(member, "removed", [role.name])
                    except (discord.Forbidden, discord.HTTPException):
                        log.exception("Could not expire temporary role guild=%s role=%s", guild.id, role.id)
                        keep.append(item)
                        continue
                changed = True
            if changed or len(keep) != len(assignments):
                cfg["temporary_assignments"] = keep
                custom["role_management"] = cfg
                await asyncio.to_thread(_write_custom, guild.id, custom)

    @temporary_role_watch.before_loop
    async def before_temporary_role_watch(self) -> None:
        await self.bot.wait_until_ready()


async def setup_role_music(bot: commands.Bot) -> None:
    await bot.add_cog(RoleMusicCog(bot))
