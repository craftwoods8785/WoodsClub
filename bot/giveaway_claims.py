import asyncio
import logging
import re
from datetime import datetime, timezone, timedelta

import discord
from sqlalchemy.exc import IntegrityError

from database.core import SessionLocal
from database.models import Giveaway, GiveawayClaim, PremiumUser, ServerConfig

log = logging.getLogger("woodsclub.giveaway_claims")
PANEL_CUSTOM_ID = "woodsclub:giveaway-claim:open"


def _settings(guild_id):
    with SessionLocal() as db:
        config = db.get(ServerConfig, int(guild_id))
        data = dict((config.custom_data or {}).get("giveaway_claim", {})) if config else {}
        return data


def _is_claim_staff(member, role_ids):
    if not isinstance(member, discord.Member):
        return False
    perms = member.guild_permissions
    if perms.administrator or perms.manage_guild:
        return True
    return any(int(role.id) in role_ids for role in member.roles)


def _reserve_claim(guild_id, user_id):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=48)
    with SessionLocal() as db:
        config = db.get(ServerConfig, int(guild_id))
        if not config:
            return {"error": "Giveaway claims are not configured for this server."}
        settings = dict((config.custom_data or {}).get("giveaway_claim", {}))
        manager_id = settings.get("manager_id")
        premium = bool(settings.get("owner_bypass"))
        if str(manager_id or "").isdigit():
            premium_row = db.get(PremiumUser, int(manager_id))
            if premium_row and premium_row.expires_at:
                expiry = premium_row.expires_at
                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)
                premium = premium or expiry.astimezone(timezone.utc) > now
        if not str(settings.get("channel_id") or "").isdigit():
            return {"error": "The giveaway claim channel has not been configured yet."}

        pending = db.query(GiveawayClaim).filter(
            GiveawayClaim.guild_id == int(guild_id),
            GiveawayClaim.user_id == int(user_id),
            GiveawayClaim.status.in_(["opening", "open"]),
        ).first()
        if pending:
            return {"error": "⏳ You already have a pending giveaway reward. Please continue in your existing claim ticket.", "pending": True}

        recent = db.query(Giveaway).filter(
            Giveaway.guild_id == int(guild_id),
            Giveaway.status == "ended",
        ).order_by(Giveaway.ends_at.desc()).all()

        eligible = []
        for giveaway in recent:
            ended_at = giveaway.ends_at
            if ended_at.tzinfo is None:
                ended_at = ended_at.replace(tzinfo=timezone.utc)
            if ended_at < cutoff or ended_at > now:
                continue
            winner_ids = giveaway.winner_ids or []
            if int(user_id) not in {int(value) for value in winner_ids}:
                continue
            existing = db.query(GiveawayClaim).filter_by(
                giveaway_id=giveaway.id, user_id=int(user_id)
            ).first()
            if existing and existing.status in {"opening", "open", "rewarded"}:
                continue
            eligible.append((giveaway, existing))

        if not eligible:
            return {"error": "You don't have an unclaimed giveaway reward from the last 48 hours in this server."}

        giveaway, existing = eligible[0]
        if existing:
            existing.status = "opening"
            existing.claimed_at = now
            existing.rewarded_at = None
            existing.rewarded_by = None
            claim = existing
        else:
            claim = GiveawayClaim(
                guild_id=int(guild_id),
                giveaway_id=int(giveaway.id),
                user_id=int(user_id),
                prize=str(giveaway.prize)[:200],
                status="opening",
            )
            db.add(claim)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return {"error": "A claim for this giveaway is already being opened. Please try again in a moment."}

        return {
            "claim_id": int(claim.id),
            "giveaway_id": int(giveaway.id),
            "prize": str(giveaway.prize),
            "channel_id": int(settings["channel_id"]),
            "support_roles": [int(x) for x in settings.get("support_roles", []) if str(x).isdigit()][:10],
            "category_id": int(config.ticket_category) if config.ticket_category else None,
            "title": str((settings.get("title") if premium else None) or "Giveaway Reward Claim")[:256],
            "message": str((settings.get("message") if premium else None) or "A winner has opened a reward claim. Staff, please verify the winner and deliver the prize.")[:3500],
        }


def _finish_open(claim_id, channel_id, message_id):
    with SessionLocal() as db:
        row = db.get(GiveawayClaim, int(claim_id))
        if not row or row.status != "opening":
            return False
        row.ticket_channel_id = int(channel_id)
        row.ticket_message_id = int(message_id)
        row.status = "open"
        db.commit()
        return True


def _fail_open(claim_id):
    with SessionLocal() as db:
        row = db.get(GiveawayClaim, int(claim_id))
        if row and row.status == "opening":
            row.status = "failed"
            db.commit()


def _mark_rewarded(claim_id, guild_id, channel_id, staff_id):
    with SessionLocal() as db:
        row = db.get(GiveawayClaim, int(claim_id))
        if not row or row.guild_id != int(guild_id) or row.ticket_channel_id != int(channel_id):
            return {"error": "This reward claim could not be found."}
        if row.status == "rewarded":
            return {"ok": True, "already_rewarded": True, "user_id": int(row.user_id), "prize": row.prize}
        if row.status != "open":
            return {"error": "This claim ticket is not open."}
        row.status = "rewarded"
        row.rewarded_at = datetime.now(timezone.utc)
        row.rewarded_by = int(staff_id)
        db.commit()
        return {"ok": True, "user_id": int(row.user_id), "prize": row.prize}


class GiveawayClaimPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(
            label="Claim Giveaway Reward",
            emoji="🎁",
            style=discord.ButtonStyle.success,
            custom_id=PANEL_CUSTOM_ID,
        ))
        self.children[0].callback = self.claim

    async def claim(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not interaction.guild:
            return await interaction.followup.send("Giveaway rewards can only be claimed inside a server.", ephemeral=True)

        panel_settings = await asyncio.to_thread(_settings, interaction.guild.id)
        configured_channel = panel_settings.get("channel_id")
        if not str(configured_channel or "").isdigit() or int(interaction.channel_id or 0) != int(configured_channel):
            return await interaction.followup.send("Please use the configured giveaway claim channel for this server.", ephemeral=True)

        result = await asyncio.to_thread(_reserve_claim, interaction.guild.id, interaction.user.id)
        if result.get("error"):
            return await interaction.followup.send(result["error"], ephemeral=True)

        guild = interaction.guild
        member = interaction.user
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
        }
        if guild.me:
            overwrites[guild.me] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                manage_channels=True, manage_messages=True,
            )
        support_roles = []
        staff_role_ids = set(result["support_roles"])
        staff_role_ids.update(
            role.id for role in guild.roles
            if role.permissions.administrator or role.permissions.manage_guild
        )
        for role_id in staff_role_ids:
            role = guild.get_role(role_id)
            if role:
                if role_id in result["support_roles"]:
                    support_roles.append(role)
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True,
                )

        category = guild.get_channel(result["category_id"]) if result["category_id"] else None
        if not isinstance(category, discord.CategoryChannel):
            category = None
        safe_name = re.sub(r"[^a-z0-9-]+", "-", member.display_name.lower()).strip("-")[:18] or "winner"
        try:
            channel = await guild.create_text_channel(
                name=f"claim-{safe_name}"[:90],
                category=category,
                overwrites=overwrites,
                topic=f"WoodsClub giveaway claim | claim:{result['claim_id']} | winner:{member.id}",
                reason=f"Giveaway reward claim opened by {member}",
            )
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Could not create giveaway claim ticket guild=%s claim=%s", guild.id, result["claim_id"])
            await asyncio.to_thread(_fail_open, result["claim_id"])
            return await interaction.followup.send(
                "❌ I couldn't create your private claim ticket. Please contact server staff.",
                ephemeral=True,
            )

        embed = discord.Embed(
            title=result["title"],
            description=result["message"],
            color=0xD4AF37,
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Winner", value=member.mention, inline=True)
        embed.add_field(name="Prize", value=result["prize"], inline=True)
        embed.add_field(name="Giveaway", value=f"#{result['giveaway_id']}", inline=True)
        embed.set_footer(text="WoodsClub • Giveaway Reward Claims")
        try:
            ticket_message = await channel.send(
                content=" ".join(role.mention for role in support_roles) or member.mention,
                embed=embed,
                view=GiveawayClaimTicketView(result["claim_id"]),
                allowed_mentions=discord.AllowedMentions(users=[member], roles=support_roles, everyone=False),
            )
            saved = await asyncio.to_thread(_finish_open, result["claim_id"], channel.id, ticket_message.id)
            if not saved:
                await channel.delete(reason="Giveaway claim could not be saved")
                return await interaction.followup.send("❌ The claim could not be saved. Please try again.", ephemeral=True)
        except Exception:
            log.exception("Could not finalize giveaway claim ticket claim=%s", result["claim_id"])
            await asyncio.to_thread(_fail_open, result["claim_id"])
            try:
                await channel.delete(reason="Giveaway claim setup failed")
            except discord.HTTPException:
                pass
            return await interaction.followup.send("❌ I could not finish creating your claim ticket. Please contact staff.", ephemeral=True)
        await interaction.followup.send(f"🎁 Your private reward claim ticket is ready: {channel.mention}", ephemeral=True)


class GiveawayClaimTicketView(discord.ui.View):
    def __init__(self, claim_id):
        super().__init__(timeout=None)
        self.claim_id = int(claim_id)

    @discord.ui.button(label="Reward Given", emoji="✅", style=discord.ButtonStyle.success, custom_id="woodsclub:giveaway-claim:reward")
    async def reward_given(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message("This action is only available to server staff.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        settings = await asyncio.to_thread(_settings, interaction.guild.id)
        role_ids = {int(x) for x in settings.get("support_roles", []) if str(x).isdigit()} | {r.id for r in interaction.guild.roles if r.permissions.administrator or r.permissions.manage_guild}
        if not _is_claim_staff(interaction.user, role_ids):
            return await interaction.followup.send("You need an authorized support role or Manage Server permission to confirm rewards.", ephemeral=True)
        await interaction.followup.send(
            "⚠️ **Confirm reward delivery**\nHave you actually delivered this giveaway prize to the winner?",
            view=GiveawayClaimConfirmView(self.claim_id),
            ephemeral=True,
        )


class GiveawayClaimConfirmView(discord.ui.View):
    def __init__(self, claim_id):
        super().__init__(timeout=120)
        self.claim_id = int(claim_id)

    @discord.ui.button(label="Confirm — Reward Delivered", emoji="🔒", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return await interaction.response.send_message("This action is only available to server staff.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        settings = await asyncio.to_thread(_settings, interaction.guild.id)
        role_ids = {int(x) for x in settings.get("support_roles", []) if str(x).isdigit()} | {r.id for r in interaction.guild.roles if r.permissions.administrator or r.permissions.manage_guild}
        if not _is_claim_staff(interaction.user, role_ids):
            return await interaction.followup.send("You are not authorized to confirm this reward.", ephemeral=True)
        result = await asyncio.to_thread(
            _mark_rewarded, self.claim_id, interaction.guild.id, interaction.channel_id, interaction.user.id
        )
        if result.get("error"):
            return await interaction.followup.send(result["error"], ephemeral=True)

        await interaction.edit_original_response(content="✅ Reward delivery confirmed. This claim ticket is now closed.", view=None)
        channel = interaction.guild.get_channel(interaction.channel_id)
        if channel:
            try:
                await channel.send(f"✅ {interaction.user.mention} confirmed that **{result['prize']}** was delivered to <@{result['user_id']}>. This ticket is now closed.")
            except discord.HTTPException:
                log.exception("Could not post reward-delivered notice claim=%s", self.claim_id)
            overwrites = channel.overwrites
            winner = interaction.guild.get_member(result["user_id"])
            if winner:
                overwrites[winner] = discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True)
            for role_id in role_ids:
                role = interaction.guild.get_role(role_id)
                if role:
                    overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True)
            try:
                await channel.edit(name=f"rewarded-{self.claim_id}", overwrites=overwrites, reason="Giveaway reward delivered and claim closed")
            except discord.HTTPException:
                log.exception("Reward confirmed but claim channel could not be locked claim=%s", self.claim_id)

            # Keep the completed ticket visible briefly, then remove only the
            # Discord channel. The GiveawayClaim database record stays intact.
            try:
                await asyncio.sleep(10)
                await channel.delete(reason=f"Giveaway reward claim {self.claim_id} completed; ticket auto-cleanup")
                log.info("Deleted completed giveaway claim ticket claim=%s channel=%s", self.claim_id, channel.id)
            except discord.NotFound:
                log.info("Completed giveaway claim ticket already deleted claim=%s", self.claim_id)
            except discord.Forbidden:
                log.exception("Missing permission to delete completed giveaway claim ticket claim=%s", self.claim_id)
            except discord.HTTPException:
                log.exception("Could not delete completed giveaway claim ticket claim=%s", self.claim_id)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Reward confirmation cancelled. The ticket remains open.", view=None)


def setup(bot):
    bot.add_view(GiveawayClaimPanelView())
    try:
        with SessionLocal() as db:
            rows = db.query(GiveawayClaim).filter(GiveawayClaim.status.in_(["open", "rewarded"])).all()
            for row in rows:
                if row.ticket_message_id:
                    bot.add_view(GiveawayClaimTicketView(row.id), message_id=int(row.ticket_message_id))
    except Exception:
        log.exception("Could not restore persistent giveaway claim controls")
