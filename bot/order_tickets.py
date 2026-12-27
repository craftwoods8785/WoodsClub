"""Website marketplace orders -> private Discord order tickets.

The website and bot share the same PostgreSQL WebsiteOrder row. No second
order/ticket status store is introduced.
"""
import asyncio
import logging
import re
from datetime import datetime, timezone

import discord
from discord.ext import commands, tasks

from database.core import SessionLocal
from database.models import WebsiteDiscordLink, WebsiteOrder, WebsiteOrderEvent
from shared.config import OWNER_ID

log = logging.getLogger("woodsclub.order_tickets")
ORDER_CATEGORY_ID = 1586562696378191882
TERMINAL_STATUSES = {"completed", "cancelled"}
STATUS_LABELS = {
    "awaiting_discord_ticket": "Waiting for Discord Ticket",
    "ticket_created": "Ticket Created",
    "discussion": "Discussion",
    "payment_pending": "Payment Pending",
    "accepted": "Accepted",
    "in_progress": "In Progress",
    "completed": "Completed",
    "cancelled": "Cancelled",
}


def _safe(value, limit=1000):
    value = str(value or "").strip()
    return value[:limit] if value else "Not provided"


def _order_snapshot(order_id):
    with SessionLocal() as db:
        order = db.get(WebsiteOrder, str(order_id))
        if not order:
            return None
        return {
            "id": order.id,
            "status": order.status,
            "service_name": order.service_name,
            "requirements": dict(order.requirements or {}),
            "channel_id": int(order.discord_ticket_channel_id) if order.discord_ticket_channel_id else None,
        }


def _order_embed(data):
    req = data["requirements"]
    package = req.get("package") or {}
    status = data["status"]
    color = 0x2ECC71 if status == "completed" else 0xE74C3C if status == "cancelled" else 0xD4AF37
    embed = discord.Embed(
        title=f"🧾 WoodsClub Order • {data['id']}",
        description=f"**Service:** {_safe(data['service_name'], 120)}\n**Status:** **{STATUS_LABELS.get(status, status.replace('_', ' ').title())}**",
        color=color,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Project", value=_safe(req.get("project_title"), 200), inline=False)
    embed.add_field(name="Package", value=_safe(package.get("name"), 150), inline=True)
    embed.add_field(name="Quoted price", value=_safe(f"₹{package.get('final_price')}" if package.get("final_price") else "Custom quote", 100), inline=True)
    embed.add_field(name="Payment method", value=_safe(req.get("payment_method"), 100), inline=True)
    embed.add_field(name="Phone number", value=_safe(req.get("phone_number"), 80), inline=True)
    embed.add_field(name="Discord username", value=_safe(req.get("discord_username"), 120), inline=True)
    embed.add_field(name="Platform / version", value=_safe(" / ".join(x for x in [req.get("platform"), req.get("version")] if x), 160), inline=True)
    embed.add_field(name="Budget", value=_safe(req.get("budget"), 100), inline=True)
    details = str(req.get("requirements") or "Not provided").strip()[:4000]
    for index in range(0, len(details), 1000):
        chunk = details[index:index + 1000]
        embed.add_field(
            name=f"Project details ({index // 1000 + 1})",
            value=chunk or "Not provided",
            inline=False,
        )
    embed.set_footer(text="WoodsClub Orders • Made by Himanshu")
    return embed


def _set_order_status(order_id, status, actor_id):
    with SessionLocal() as db:
        order = db.get(WebsiteOrder, str(order_id))
        if not order:
            return {"error": "This order could not be found."}
        if order.status in TERMINAL_STATUSES:
            return {"error": f"This order is already {order.status}."}
        if status not in {"accepted", "completed", "cancelled"}:
            return {"error": "Invalid order status."}
        order.status = status
        order.updated_at = datetime.now(timezone.utc)
        db.add(WebsiteOrderEvent(
            order_id=order.id,
            actor_account_id=None,
            status=status,
            note=f"Updated from Discord by user {int(actor_id)}.",
        ))
        db.commit()
    return {"ok": True}


class OrderStatusView(discord.ui.View):
    def __init__(self, order_id, status="ticket_created"):
        super().__init__(timeout=None)
        self.order_id = str(order_id)
        terminal = status in TERMINAL_STATUSES
        actions = [
            ("Accept Order", "accept", discord.ButtonStyle.success, "✅"),
            ("Order Completed", "complete", discord.ButtonStyle.primary, "🏁"),
            ("Cancel Order", "cancel", discord.ButtonStyle.danger, "✖️"),
        ]
        for label, action, style, emoji in actions:
            button = discord.ui.Button(
                label=label, style=style, emoji=emoji,
                custom_id=f"wc-order:{self.order_id}:{action}",
                disabled=terminal,
            )
            async def callback(interaction, selected=action):
                status_map = {"accept": "accepted", "complete": "completed", "cancel": "cancelled"}
                await self._change(interaction, status_map[selected])
            button.callback = callback
            self.add_item(button)

    async def _change(self, interaction, status):
        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        is_owner = int(interaction.user.id) == int(OWNER_ID or 0)
        is_staff = bool(member and (
            member.guild_permissions.administrator or member.guild_permissions.manage_guild
        ))
        if not (is_owner or is_staff):
            return await interaction.response.send_message(
                "Only WoodsClub staff or the server owner can update this order.",
                ephemeral=True,
            )
        await interaction.response.defer(ephemeral=True)
        result = await asyncio.to_thread(_set_order_status, self.order_id, status, interaction.user.id)
        if result.get("error"):
            return await interaction.followup.send(result["error"], ephemeral=True)
        data = await asyncio.to_thread(_order_snapshot, self.order_id)
        if data and interaction.message:
            await interaction.message.edit(
                embed=_order_embed(data),
                view=OrderStatusView(self.order_id, data["status"]),
            )
        await interaction.followup.send(
            f"Order **{self.order_id}** updated to **{STATUS_LABELS[status]}**. The website will show the same status.",
            ephemeral=True,
        )


def _all_pending_orders():
    with SessionLocal() as db:
        rows = db.query(WebsiteOrder, WebsiteDiscordLink.discord_user_id).join(
            WebsiteDiscordLink, WebsiteDiscordLink.account_id == WebsiteOrder.account_id
        ).filter(
            WebsiteOrder.status == "awaiting_discord_ticket",
            WebsiteOrder.discord_ticket_channel_id.is_(None),
        ).order_by(WebsiteOrder.created_at.asc()).limit(100).all()
        return [
            (str(order.id), int(discord_user_id))
            for order, discord_user_id in rows
            if str((order.requirements or {}).get("verified_discord_user_id") or "") == str(int(discord_user_id))
        ]


def _pending_orders_for_user(discord_user_id):
    with SessionLocal() as db:
        link = db.get(WebsiteDiscordLink, int(discord_user_id))
        if not link:
            return []
        rows = db.query(WebsiteOrder).filter(
            WebsiteOrder.account_id == int(link.account_id),
            WebsiteOrder.status == "awaiting_discord_ticket",
            WebsiteOrder.discord_ticket_channel_id.is_(None),
        ).order_by(WebsiteOrder.created_at.asc()).all()
        return [
            row.id for row in rows
            if str((row.requirements or {}).get("verified_discord_user_id") or "") == str(int(discord_user_id))
        ]


def _save_ticket_link(order_id, channel_id, guild_id, message_id):
    with SessionLocal() as db:
        order = db.get(WebsiteOrder, str(order_id))
        if not order or order.discord_ticket_channel_id:
            return False
        if order.status in TERMINAL_STATUSES:
            return False
        req = dict(order.requirements or {})
        req["discord_guild_id"] = str(int(guild_id))
        req["discord_ticket_message_id"] = str(int(message_id))
        order.requirements = req
        order.discord_ticket_channel_id = int(channel_id)
        order.status = "ticket_created"
        order.updated_at = datetime.now(timezone.utc)
        db.add(WebsiteOrderEvent(
            order_id=order.id,
            actor_account_id=order.account_id,
            status="ticket_created",
            note=f"Private Discord order ticket created in channel {int(channel_id)}.",
        ))
        db.commit()
        return True


class WebsiteOrderTickets(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._order_locks = {}

    async def cog_load(self):
        self.provision_pending_orders.start()
        self.sync_order_statuses.start()

    async def cog_unload(self):
        self.provision_pending_orders.cancel()
        self.sync_order_statuses.cancel()

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        # Discord channel IDs are globally unique; the configured category
        # ensures this listener only provisions tickets in the intended server.
        category = member.guild.get_channel(ORDER_CATEGORY_ID)
        if not isinstance(category, discord.CategoryChannel):
            return
        try:
            order_ids = await asyncio.to_thread(_pending_orders_for_user, member.id)
        except Exception:
            log.exception("Could not find pending website orders for Discord user %s", member.id)
            return
        for order_id in order_ids:
            await self._create_order_ticket(member, category, order_id)

    async def _create_order_ticket(self, member, category, order_id):
        lock = self._order_locks.setdefault(str(order_id), asyncio.Lock())
        async with lock:
            await self._create_order_ticket_locked(member, category, order_id)

    async def _create_order_ticket_locked(self, member, category, order_id):
        data = await asyncio.to_thread(_order_snapshot, order_id)
        if not data or data["status"] != "awaiting_discord_ticket" or data["channel_id"]:
            return
        safe_user = re.sub(r"[^a-z0-9-]+", "-", member.name.lower()).strip("-")[:24] or "customer"
        safe_order = re.sub(r"[^A-F0-9]+", "", order_id.upper())[-4:] or "order"
        channel_name = f"order-{safe_user}-{safe_order}"[:100]
        guild = member.guild
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True),
        }
        if guild.me:
            overwrites[guild.me] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                manage_channels=True, manage_messages=True,
            )
        for role in guild.roles:
            if role.is_default():
                continue
            if role.permissions.administrator or role.permissions.manage_guild:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True,
                )
        owner = guild.get_member(int(OWNER_ID or 0)) if int(OWNER_ID or 0) else None
        if owner:
            overwrites[owner] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
            )
        try:
            channel = await guild.create_text_channel(
                name=channel_name,
                category=category,
                overwrites=overwrites,
                topic=f"WoodsClub website order {order_id} | customer:{member.id}",
                reason=f"Website order {order_id} joined by verified customer",
            )
            await channel.send(
                member.mention,
                allowed_mentions=discord.AllowedMentions(users=[member], roles=False, everyone=False),
            )
            fresh = await asyncio.to_thread(_order_snapshot, order_id)
            if not fresh:
                await channel.delete(reason="Website order disappeared during ticket setup")
                return
            message = await channel.send(
                embed=_order_embed(fresh),
                view=OrderStatusView(order_id, fresh["status"]),
                allowed_mentions=discord.AllowedMentions.none(),
            )
            saved = await asyncio.to_thread(
                _save_ticket_link, order_id, channel.id, guild.id, message.id
            )
            if not saved:
                await channel.delete(reason="Website order was already linked or closed")
                return
            linked_snapshot = await asyncio.to_thread(_order_snapshot, order_id)
            if linked_snapshot:
                await message.edit(
                    embed=_order_embed(linked_snapshot),
                    view=OrderStatusView(order_id, linked_snapshot["status"]),
                )
            log.info("Created website order ticket order=%s channel=%s user=%s", order_id, channel.id, member.id)
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Could not create Discord order ticket order=%s user=%s", order_id, member.id)
            try:
                if "channel" in locals():
                    await channel.delete(reason="Website order ticket setup failed")
            except discord.HTTPException:
                pass

    @tasks.loop(seconds=30)
    async def provision_pending_orders(self):
        # Also catches orders placed by members who had already joined, and
        # joins that occurred while the bot was offline.
        try:
            pending = await asyncio.to_thread(_all_pending_orders)
        except Exception:
            log.exception("Pending website order scan failed")
            return
        categories = {
            guild.id: guild.get_channel(ORDER_CATEGORY_ID)
            for guild in self.bot.guilds
        }
        for order_id, discord_user_id in pending:
            for guild in self.bot.guilds:
                category = categories.get(guild.id)
                if not isinstance(category, discord.CategoryChannel):
                    continue
                member = guild.get_member(discord_user_id)
                if member is None:
                    continue
                await self._create_order_ticket(member, category, order_id)
                break

    @provision_pending_orders.before_loop
    async def before_provision_pending_orders(self):
        await self.bot.wait_until_ready()

    @tasks.loop(seconds=30)
    async def sync_order_statuses(self):
        def _load_linked_orders():
            with SessionLocal() as db:
                rows = db.query(WebsiteOrder).filter(
                    WebsiteOrder.discord_ticket_channel_id.is_not(None)
                ).all()
                return [
                    (
                        row.id, int(row.discord_ticket_channel_id),
                        dict(row.requirements or {}), row.status,
                        row.service_name,
                    )
                    for row in rows
                ]

        try:
            rows = await asyncio.to_thread(_load_linked_orders)
        except Exception:
            log.exception("Website order status sync database read failed")
            return
        for order_id, channel_id, req, status, service_name in rows:
            guild_id = int(req.get("discord_guild_id") or 0)
            message_id = int(req.get("discord_ticket_message_id") or 0)
            if not guild_id or not message_id:
                continue
            guild = self.bot.get_guild(guild_id)
            channel = guild.get_channel(channel_id) if guild else None
            if not isinstance(channel, discord.TextChannel):
                continue
            try:
                message = await channel.fetch_message(message_id)
                snapshot = {
                    "id": order_id, "status": status,
                    "service_name": service_name, "requirements": req,
                    "channel_id": channel_id,
                }
                await message.edit(
                    embed=_order_embed(snapshot),
                    view=OrderStatusView(order_id, status),
                )
            except discord.NotFound:
                log.warning("Order status message missing order=%s channel=%s", order_id, channel_id)
            except discord.Forbidden:
                log.warning("No permission to sync order status order=%s channel=%s", order_id, channel_id)
            except discord.HTTPException:
                log.exception("Discord order status sync failed order=%s", order_id)

    @sync_order_statuses.before_loop
    async def before_sync_order_statuses(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(WebsiteOrderTickets(bot))
    # Register restart-safe controls for every existing website order ticket.
    def _active_order_ids():
        with SessionLocal() as db:
            return [
                (row.id, row.status)
                for row in db.query(WebsiteOrder).filter(
                    WebsiteOrder.discord_ticket_channel_id.is_not(None)
                ).all()
            ]
    try:
        for order_id, status in await asyncio.to_thread(_active_order_ids):
            bot.add_view(OrderStatusView(order_id, status))
    except Exception:
        log.exception("Could not restore persistent website order buttons")
