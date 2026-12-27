import asyncio, io, logging, random, re, os, secrets, calendar
from collections import defaultdict, deque
from datetime import datetime, timezone, timedelta
import discord
from discord import app_commands
from discord.ext import commands, tasks
from shared.config import DISCORD_TOKEN, LOG_LEVEL, OWNER_ID, GROQ_API_KEY, AI_HELP_CHANNEL_ID, AI_HELP_GUILD_ID, WEB_URL, WEBSITE_SUPPORT_GUILD_ID
from database.core import init_db, SessionLocal
from database.models import *
from bot.services.ai_service import handle_message, moderation_suggestion, welcome_assistant, handle_woodsclub_helper
from bot.profile_card import build_profile_card
from bot.rpg import register_rpg, LOOT, level_up, MAX_LEVEL

logging.basicConfig(level=getattr(logging, LOG_LEVEL.upper(), logging.INFO), format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("woodsclub.friday").setLevel(logging.WARNING)
log=logging.getLogger("woodsclub")
PHASE1_XP_COOLDOWN=60
WOODSCLUB_WEB = WEB_URL
WOODSCLUB_DOCS = WOODSCLUB_WEB + "/docs"
WOODSCLUB_SUPPORT = WOODSCLUB_WEB + "/support"
WOODSCLUB_STATUS = WOODSCLUB_WEB + "/status"
WOODSCLUB_SETUP = WOODSCLUB_WEB + "/setup"


def setup_embed(guild):
    e = discord.Embed(
        title="🌲 Welcome to WoodsClub",
        description=(
            f"**{guild.name}** is now connected to WoodsClub.\n\n"
            "Open the dashboard, choose your channels, configure your systems, "
            "and launch your community.\n\n"
            "✨ **Website-first control**\n"
            "🛡️ Moderation • 🎫 Tickets • 💰 Economy • 🤖 FRIDAY AI • 📊 Analytics"
        ),
        color=0x8B5CF6,
    )
    e.add_field(name="🚀 Quick Start", value="1. Open Dashboard\n2. Select this server\n3. Configure your core modules\n4. Test with /help and /ping", inline=False)
    e.add_field(name="📚 Need Help?", value="Use the documentation or open the WoodsClub Support Center.", inline=False)
    e.set_footer(text="WoodsClub • Made by Himanshu")
    return e


class SetupView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        # Use plain link buttons intentionally. Some Discord clients/API versions
        # reject certain Unicode symbols as button emoji payloads.
        self.add_item(discord.ui.Button(
            label="Quick Setup",
            style=discord.ButtonStyle.link,
            url=WOODSCLUB_SETUP,
            emoji=None,
        ))
        self.add_item(discord.ui.Button(
            label="Documentation",
            style=discord.ButtonStyle.link,
            url=WOODSCLUB_DOCS,
            emoji=None,
        ))
        self.add_item(discord.ui.Button(
            label="Support",
            style=discord.ButtonStyle.link,
            url=WOODSCLUB_SUPPORT,
            emoji=None,
        ))
        self.add_item(discord.ui.Button(
            label="System Status",
            style=discord.ButtonStyle.link,
            url=WOODSCLUB_STATUS,
            emoji=None,
        ))


_phase1_last={}
_spam_tracker=defaultdict(deque)
_invite_cache={}


async def _refresh_invite_cache(guild):
    """Refresh the active invite-use snapshot used to attribute member joins."""
    try:
        invites=await guild.invites()
    except (discord.Forbidden,discord.HTTPException) as exc:
        log.warning("Invite tracker could not read invites guild=%s: %s",guild.id,exc)
        return None
    snapshot={}
    for invite in invites:
        uses=invite.uses
        if uses is None:
            continue
        inviter_id=invite.inviter.id if invite.inviter else None
        snapshot[str(invite.code)]=(int(uses),int(inviter_id) if inviter_id else None)
    _invite_cache[guild.id]=snapshot
    return snapshot


async def _resolve_inviter(guild):
    """Return the inviter whose invite-use count increased for this join."""
    previous=_invite_cache.get(guild.id)
    current=await _refresh_invite_cache(guild)
    if previous is None or current is None:
        return None
    candidates=[]
    for code,(uses,inviter_id) in current.items():
        if not inviter_id:
            continue
        old_uses=previous.get(code,(0,None))[0]
        if uses>old_uses:
            candidates.append((uses-old_uses,inviter_id,code))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][1]


ACHIEVEMENT_DEFS=[("first_steps","First Steps","Send your first WoodsClub message.",25,100),("woods_explorer","Woods Explorer","Reach 100 global XP.",50,250),("woods_member","Woods Member","Send 7 messages.",75,500),("active_member","Active Member","Send 100 messages.",150,1000),("community_builder","Community Builder","Reach 500 XP.",250,1500),("woods_warrior","Woods Warrior","Reach level 10.",500,2500),("woods_legend","Woods Legend","Reach level 25.",1000,5000),("forest_master","Forest Master","Reach 10,000 XP.",2500,10000)]


def _award_phase1_xp_sync(user_id):
    now=datetime.now(timezone.utc).timestamp()
    if now-_phase1_last.get(user_id,0)<PHASE1_XP_COOLDOWN:
        return None
    _phase1_last[user_id]=now
    with SessionLocal() as db:
        p=db.get(PlayerProgress,user_id) or PlayerProgress(user_id=user_id)
        db.add(p)
        old_level=max(1,int(p.level or 1))
        p.xp=(p.xp or 0)+10
        p.messages=(p.messages or 0)+1
        p.level=max(1,1+p.xp//100)
        for ach in db.query(Achievement).all():
            if db.query(UserAchievement).filter_by(user_id=user_id,achievement_id=ach.id).first(): continue
            ok=((ach.code=="first_steps" and p.messages>=1) or (ach.code=="woods_explorer" and p.xp>=100) or (ach.code=="woods_member" and p.messages>=7) or (ach.code=="active_member" and p.messages>=100) or (ach.code=="community_builder" and p.xp>=500) or (ach.code=="woods_warrior" and p.level>=10) or (ach.code=="woods_legend" and p.level>=25) or (ach.code=="forest_master" and p.xp>=10000))
            if ok:
                try:
                    with db.begin_nested():
                        db.add(UserAchievement(user_id=user_id,achievement_id=ach.id))
                        db.flush()
                except Exception as exc:
                    if exc.__class__.__name__ not in {"IntegrityError", "UniqueViolation"}:
                        log.exception("Achievement unlock failed user=%s achievement=%s", user_id, ach.id)
                    continue
                p.xp+=ach.xp_reward
                if ach.coin_reward: account(db,user_id).balance+=ach.coin_reward
        p.level=max(1,1+p.xp//100)
        new_level=int(p.level)
        level_reward=sum(100*level for level in range(old_level+1,new_level+1))
        if level_reward:
            account(db,user_id).balance+=level_reward
        db.commit()
    return old_level,new_level,level_reward


async def award_phase1_xp(message):
    # SQLAlchemy is synchronous; run progression work off the Discord event loop.
    result=await asyncio.to_thread(_award_phase1_xp_sync, message.author.id)
    if not result:
        return
    old_level,new_level,reward=result
    if new_level<=old_level:
        return
    try:
        await message.channel.send(
            f"🌎 **Global Level Up!** {message.author.mention} reached **Level {new_level}**!\n"
            f"💰 Global reward: **{money(reward)}**",
            allowed_mentions=discord.AllowedMentions(users=[message.author]),
        )
    except discord.HTTPException:
        log.exception("Global level-up announcement failed guild=%s channel=%s user=%s", getattr(message.guild,"id",None), getattr(message.channel,"id",None), message.author.id)


def _premium_active_db(db,user_id):
    row=db.get(PremiumUser,int(user_id))
    if not row or not row.expires_at:
        return False
    expires=row.expires_at
    if expires.tzinfo is None:
        expires=expires.replace(tzinfo=timezone.utc)
    return expires.astimezone(timezone.utc)>datetime.now(timezone.utc)


def _server_progress_sync(guild_id,user_id,xp_delta=0,set_xp=None,set_level=None):
    with SessionLocal() as db:
        cfg=db.get(ServerConfig,int(guild_id))
        if not cfg:
            return {"error":"not_configured"}
        data=dict(cfg.custom_data or {})
        if not data.get("xp_enabled",True):
            return {"error":"disabled"}
        profile=db.get(LevelProfile,(int(guild_id),int(user_id))) or LevelProfile(guild_id=int(guild_id),user_id=int(user_id))
        db.add(profile)
        old_level=max(1,int(profile.level or 1))
        if set_level is not None:
            target=max(1,min(int(set_level),10000))
            profile.xp=max(0,(target-1)*100)
        elif set_xp is not None:
            profile.xp=max(0,min(int(set_xp),1_000_000_000))
        else:
            profile.xp=max(0,int(profile.xp or 0)+int(xp_delta or 0))
        profile.level=max(1,1+int(profile.xp)//100)
        new_level=int(profile.level)
        rewards=data.get("level_role_rewards",[])
        if not isinstance(rewards,list):
            rewards=[]
        premium=_premium_active_db(db,data.get("levels_manager_id") or 0)
        active_rewards=rewards[:20 if premium else 10]
        crossed=[]
        if new_level>old_level:
            for item in active_rewards:
                if not isinstance(item,dict): continue
                try:
                    level=int(item.get("level",0)); role_id=int(item.get("role_id",0))
                except (TypeError,ValueError):
                    continue
                if role_id and old_level<level<=new_level:
                    crossed.append(role_id)
        channel_id=data.get("level_channel")
        try: channel_id=int(channel_id) if channel_id else None
        except (TypeError,ValueError): channel_id=None
        template=str(data.get("level_message") or "🎉 {mention} reached **Level {level}** in {server}!")
        dm=bool(premium and data.get("level_dm"))
        new_xp=int(profile.xp)
        db.commit()
    return {"old_level":old_level,"new_level":new_level,"xp":new_xp,"role_ids":crossed,"channel_id":channel_id,"message":template,"dm":dm,"premium":premium}


async def _announce_server_level(guild,member,fallback_channel,result):
    if not result or result.get("new_level",0)<=result.get("old_level",0):
        return
    assigned=[]
    for role_id in result.get("role_ids",[]):
        role=guild.get_role(int(role_id))
        if role and role.is_assignable() and role not in member.roles:
            try:
                await member.add_roles(role,reason=f"WoodsClub level {result['new_level']} reward")
                assigned.append(role)
            except (discord.Forbidden,discord.HTTPException):
                log.warning("Level role reward failed guild=%s user=%s role=%s",guild.id,member.id,role_id)
    text=result.get("message") or "🎉 {mention} reached **Level {level}** in {server}!"
    text=(text.replace("{mention}",member.mention)
              .replace("{user}",member.display_name)
              .replace("{server}",guild.name)
              .replace("{level}",str(result["new_level"]))
              .replace("{xp}",str(result.get("xp",0))))
    channel=guild.get_channel(result.get("channel_id")) or fallback_channel
    try:
        await channel.send(text,allowed_mentions=discord.AllowedMentions(users=[member]))
    except discord.HTTPException:
        log.exception("Server level-up announcement failed guild=%s channel=%s user=%s",guild.id,getattr(channel,"id",None),member.id)
    if result.get("dm"):
        try:
            await member.send(text)
        except (discord.Forbidden,discord.HTTPException):
            pass





def _attach_website_order_sync(guild_id, channel_id, user_id, content):
    """Attach a website order reference to the opener's active Discord ticket."""
    match = re.search(r"\bWC-[A-F0-9]{8}\b", str(content or "").upper())
    if not match:
        return None
    if WEBSITE_SUPPORT_GUILD_ID and int(guild_id) != int(WEBSITE_SUPPORT_GUILD_ID):
        return None

    order_id = match.group(0)
    with SessionLocal() as db:
        ticket = db.query(Ticket).filter_by(
            guild_id=int(guild_id),
            channel_id=int(channel_id),
            user_id=int(user_id),
            status="open",
        ).first()
        if not ticket:
            return None

        order = db.get(WebsiteOrder, order_id)
        if not order:
            return None

        link = db.get(WebsiteDiscordLink, int(user_id))
        if not link:
            return {"status": "unlinked"}

        if int(order.account_id) != int(link.account_id):
            return {"status": "not_owner"}

        if order.status in {"cancelled", "completed"}:
            return {"status": "closed"}

        if order.discord_ticket_channel_id:
            if int(order.discord_ticket_channel_id) == int(channel_id):
                return {"status": "already_linked", "order_id": order_id}
            return {"status": "linked_elsewhere"}

        order.discord_ticket_channel_id = int(channel_id)
        order.status = "ticket_created"
        db.add(WebsiteOrderEvent(
            order_id=order_id,
            actor_account_id=int(link.account_id),
            status="ticket_created",
            note=f"Linked by the order owner in Discord ticket channel {int(channel_id)}.",
        ))
        db.commit()
        return {
            "status": "linked",
            "order_id": order_id,
            "service_name": order.service_name,
            "project_title": (order.requirements or {}).get("project_title", "Project"),
        }


def money(n): return f"{n:,} WC"

def account(db, uid):
    row=db.get(EconomyAccount,uid)
    if not row:
        row=EconomyAccount(user_id=uid,balance=0,bank=0); db.add(row); db.flush()
    return row


def bank_embed(title, description="", color=0x8B5CF6):
    embed = discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_footer(text="WoodsClub Bank • Made by Himanshu")
    return embed

class GiveawayView(discord.ui.View):
    def __init__(self, giveaway_id: int):
        super().__init__(timeout=None)
        self.giveaway_id = int(giveaway_id)
        button = discord.ui.Button(
            label="Join Giveaway",
            emoji="🎉",
            style=discord.ButtonStyle.success,
            custom_id=f"woodsclub:giveaway:{self.giveaway_id}:join",
        )
        button.callback = self.join
        self.add_item(button)
        leave = discord.ui.Button(label="Leave Giveaway", emoji="🚪", style=discord.ButtonStyle.secondary, custom_id=f"woodsclub:giveaway:{self.giveaway_id}:leave")
        leave.callback = self.leave
        self.add_item(leave)
        participants = discord.ui.Button(label="View Participants", emoji="👥", style=discord.ButtonStyle.secondary, custom_id=f"woodsclub:giveaway:{self.giveaway_id}:participants")
        participants.callback = self.view_participants
        self.add_item(participants)

    async def _refresh_message(self, interaction):
        try:
            with SessionLocal() as db:
                giveaway = db.get(Giveaway, self.giveaway_id)
                if not giveaway:
                    return
                count = db.query(GiveawayEntry).filter_by(giveaway_id=self.giveaway_id).count()
                data = (giveaway.prize, giveaway.winners, giveaway.ends_at, giveaway.custom_message, giveaway.required_role_id, giveaway.channel_id, giveaway.message_id, giveaway.status)
            if data[7] != "running":
                return
            channel = interaction.guild.get_channel(int(data[5])) if interaction.guild else None
            if channel:
                msg = await channel.fetch_message(int(data[6]))
                role = interaction.guild.get_role(int(data[4])) if data[4] and interaction.guild else None
                await msg.edit(embed=_giveaway_embed(data[0], data[1], data[2], custom_message=data[3], required_role=role, joined_count=count), view=GiveawayView(self.giveaway_id))
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.warning("Could not refresh giveaway %s message", self.giveaway_id)

    async def leave(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("Use this button inside the giveaway server.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        def remove_entry():
            with SessionLocal() as db:
                giveaway = db.get(Giveaway, self.giveaway_id)
                if not giveaway or giveaway.status != "running" or datetime.now(timezone.utc) >= giveaway.ends_at:
                    return "ended"
                entry = db.get(GiveawayEntry, (self.giveaway_id, interaction.user.id))
                if not entry:
                    return "not_joined"
                db.delete(entry)
                db.commit()
                return "removed"
        result = await asyncio.to_thread(remove_entry)
        if result == "ended":
            return await interaction.followup.send("This giveaway is no longer active.", ephemeral=True)
        if result == "not_joined":
            return await interaction.followup.send("You haven't joined this giveaway.", ephemeral=True)
        await self._refresh_message(interaction)
        await interaction.followup.send("You have left the giveaway.", ephemeral=True)

    async def view_participants(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        def load_participants():
            with SessionLocal() as db:
                giveaway = db.get(Giveaway, self.giveaway_id)
                if not giveaway:
                    return None
                rows = db.query(GiveawayEntry).filter_by(giveaway_id=self.giveaway_id).order_by(GiveawayEntry.joined_at.asc()).all()
                return giveaway.prize, giveaway.status, [int(row.user_id) for row in rows]
        data = await asyncio.to_thread(load_participants)
        if not data:
            return await interaction.followup.send("Giveaway not found.", ephemeral=True)
        prize, status, users = data
        shown = users[:20]
        lines = [f"{i}. <@{uid}>" for i, uid in enumerate(shown, 1)]
        description = f"**Prize:** {prize}\n**Status:** {status.title()}\n**Participants:** {len(users)}\n\n" + ("\n".join(lines) if lines else "No participants yet.")
        if len(users) > 20:
            description += f"\n\nShowing first 20 of {len(users)} participants."
        embed = discord.Embed(title=f"👥 Giveaway Participants • #{self.giveaway_id}", description=description, color=0xD4AF37)
        await interaction.followup.send(embed=embed, ephemeral=True)

    async def join(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        with SessionLocal() as db:
            giveaway = db.get(Giveaway, self.giveaway_id)
            if not giveaway or giveaway.status != "running":
                return await interaction.followup.send("This giveaway is no longer active.", ephemeral=True)
            if datetime.now(timezone.utc) >= giveaway.ends_at:
                return await interaction.followup.send("This giveaway has already ended.", ephemeral=True)

            required_role_id = getattr(giveaway, "required_role_id", None)
            if required_role_id:
                member = interaction.guild.get_member(interaction.user.id) if interaction.guild else None
                if member is None:
                    try:
                        member = await interaction.guild.fetch_member(interaction.user.id)
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        member = None
                if member is None or all(role.id != int(required_role_id) for role in member.roles):
                    role = interaction.guild.get_role(int(required_role_id)) if interaction.guild else None
                    role_name = role.name if role else "the required role"
                    return await interaction.followup.send(
                        f"🔒 You need the **{role_name}** role to join this giveaway.",
                        ephemeral=True,
                    )

            existing = db.get(GiveawayEntry, (self.giveaway_id, interaction.user.id))
            if existing:
                return await interaction.followup.send("You are already entered in this giveaway.", ephemeral=True)

            db.add(GiveawayEntry(giveaway_id=self.giveaway_id, user_id=interaction.user.id))
            db.commit()
            joined_count = db.query(GiveawayEntry).filter_by(giveaway_id=self.giveaway_id).count()
            channel_id = int(giveaway.channel_id)
            message_id = int(giveaway.message_id)
            prize = giveaway.prize
            winners = int(giveaway.winners)
            ends_at = giveaway.ends_at
            custom_message = giveaway.custom_message
            required_role = interaction.guild.get_role(int(required_role_id)) if required_role_id and interaction.guild else None

        try:
            channel = interaction.guild.get_channel(channel_id) if interaction.guild else None
            if channel:
                message = await channel.fetch_message(message_id)
                await message.edit(
                    embed=_giveaway_embed(
                        prize,
                        winners,
                        ends_at,
                        custom_message=custom_message,
                        required_role=required_role,
                        joined_count=joined_count,
                    ),
                    view=GiveawayView(self.giveaway_id),
                )
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.warning("Could not refresh giveaway %s participant count", self.giveaway_id)

        await interaction.followup.send("🎉 You are now entered in the giveaway!", ephemeral=True)


def _giveaway_embed(
    prize,
    winners,
    end,
    custom_message=None,
    required_role=None,
    ended=False,
    selected=None,
    joined_count=0,
):
    if ended:
        if selected:
            winner_text = ", ".join(f"<@{uid}>" for uid in selected)
            description = (
                f"🏆 **Congratulations!**\n\n"
                f"Prize: **{prize}**\n"
                f"Winner{'s' if len(selected) != 1 else ''}: {winner_text}\n"
                f"Joined: **{joined_count}**\n\n"
                "Thank you to everyone who participated!"
            )
        else:
            description = (
                f"🎉 **Giveaway ended**\n\n"
                f"Prize: **{prize}**\n"
                f"Joined: **{joined_count}**\n"
                "No valid entries were received."
            )
        embed = discord.Embed(title="🏆 Giveaway Results", description=description, color=0xe8c98f)
        embed.set_footer(text="WoodsClub • Giveaway ended")
        return embed

    description = (str(custom_message).strip() + "\n\n" if custom_message else "")
    description += "Click **Join Giveaway** below to enter. Use **View Participants** to see current entries."
    embed = discord.Embed(title="🎉 Giveaway", description=description, color=0xD4AF37, timestamp=datetime.now(timezone.utc))
    embed.add_field(name="🎁 Prize", value=str(prize)[:1024], inline=False)
    embed.add_field(name="👑 Winners", value=f"{int(winners)} winner{'s' if int(winners) != 1 else ''}", inline=True)
    embed.add_field(name="⏳ Ends", value=f"<t:{int(end.timestamp())}:R>\n<t:{int(end.timestamp())}:F>", inline=True)
    embed.add_field(name="👥 Participants", value=str(int(joined_count)), inline=True)
    if required_role:
        embed.add_field(name="🔒 Required role", value=required_role.mention, inline=False)
    embed.add_field(name="Hosted by", value="WoodsClub", inline=True)
    embed.set_footer(text="WoodsClub • Giveaway")
    return embed

@tasks.loop(seconds=30)
async def giveaway_loop():
    now = datetime.now(timezone.utc)

    def _load_due():
        with SessionLocal() as db:
            rows = db.query(Giveaway).filter(
                Giveaway.status == "running",
                Giveaway.ends_at <= now,
            ).limit(50).all()
            return [
                (row.id, row.guild_id, row.channel_id, row.message_id, row.prize,
                 row.winners, getattr(row, "required_role_id", None),
                 getattr(row, "custom_message", None), row.ends_at)
                for row in rows
            ]

    try:
        giveaway_data = await asyncio.to_thread(_load_due)
    except Exception:
        log.exception("Giveaway loop database read failed; will retry next cycle")
        return

    for giveaway_id, guild_id, channel_id, message_id, prize, winner_count, required_role_id, custom_message, end in giveaway_data:
        try:
            def _load_entries():
                with SessionLocal() as db:
                    giveaway = db.get(Giveaway, giveaway_id)
                    if not giveaway or giveaway.status != "running" or giveaway.ends_at > now:
                        return None
                    entries = db.query(GiveawayEntry).filter_by(giveaway_id=giveaway_id).all()
                    return [int(entry.user_id) for entry in entries]

            user_ids = await asyncio.to_thread(_load_entries)
            if user_ids is None:
                continue
            joined_count = len(user_ids)
            guild = bot.get_guild(guild_id)
            if guild and required_role_id:
                role = guild.get_role(int(required_role_id))
                user_ids = [uid for uid in user_ids if (member := guild.get_member(uid)) and role and role in member.roles] if role else []

            selected = random.sample(user_ids, min(int(winner_count), len(user_ids))) if user_ids else []

            def _save_result():
                with SessionLocal() as db:
                    giveaway = db.get(Giveaway, giveaway_id)
                    if not giveaway or giveaway.status != "running" or giveaway.ends_at > now:
                        return False
                    giveaway.status = "ended"
                    giveaway.winner_ids = selected
                    db.commit()
                    return True

            if not await asyncio.to_thread(_save_result):
                continue

            channel = guild.get_channel(channel_id) if guild else None
            if not channel:
                log.warning("Giveaway %s ended but channel %s was unavailable", giveaway_id, channel_id)
                continue
            result_embed = _giveaway_embed(
                prize, winner_count, end, custom_message=custom_message,
                ended=True, selected=selected, joined_count=joined_count,
            )
            message = await channel.fetch_message(message_id)
            await message.edit(embed=result_embed, view=None)
            if selected:
                mentions = " ".join(f"<@{uid}>" for uid in selected)
                await channel.send(
                    f"🎊 **Congratulations {mentions}!** You won **{prize}**! 🎊",
                    allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
                )
            else:
                await channel.send(f"🎉 The giveaway for **{prize}** has ended, but there were no eligible entries.")
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.exception("Could not publish giveaway result for giveaway %s", giveaway_id)
        except Exception:
            log.exception("Giveaway finalization failed for giveaway %s", giveaway_id)


@giveaway_loop.before_loop
async def before_giveaway_loop():
    await bot.wait_until_ready()


class WoodsBot(commands.Bot):
    def __init__(self):
        intents=discord.Intents.default(); intents.members=True; intents.message_content=True; intents.guilds=True
        super().__init__(command_prefix="!",intents=intents,help_command=None)

    async def _sync_leaderboard_identities(self):
        """Keep Discord identities cached for economy users who never use the website/app."""
        def _candidate_ids():
            with SessionLocal() as db:
                rows = db.query(EconomyAccount).order_by(
                    (EconomyAccount.balance + EconomyAccount.bank).desc(),
                    EconomyAccount.user_id.asc(),
                ).limit(100).all()
                ids = [int(row.user_id) for row in rows]
                if not ids:
                    return []

                now = datetime.now(timezone.utc)
                refresh_after = now - timedelta(hours=24)
                users = {
                    row.id: row
                    for row in db.query(User).filter(User.id.in_(ids)).all()
                }
                candidates = []
                for uid in ids:
                    cached = users.get(uid)
                    if not cached or not cached.profile_fetched_at:
                        candidates.append(uid)
                        continue
                    fetched_at = cached.profile_fetched_at
                    if fetched_at.tzinfo is None:
                        fetched_at = fetched_at.replace(tzinfo=timezone.utc)
                    if fetched_at < refresh_after or cached.username in {"Unknown User", "Member", "Discord Member"}:
                        candidates.append(uid)
                return candidates

        try:
            candidates = await asyncio.to_thread(_candidate_ids)
            if not candidates:
                return

            semaphore = asyncio.Semaphore(5)

            async def _fetch(uid):
                async with semaphore:
                    try:
                        user = await self.fetch_user(uid)
                        return uid, user
                    except (discord.NotFound, discord.Forbidden):
                        return uid, None
                    except (discord.HTTPException, discord.ConnectionClosed):
                        log.warning("Leaderboard identity lookup failed for user=%s", uid)
                        return uid, None
                    except Exception:
                        log.exception("Unexpected leaderboard identity lookup error for user=%s", uid)
                        return uid, None

            results = await asyncio.gather(*(_fetch(uid) for uid in candidates))

            def _store():
                now = datetime.now(timezone.utc)
                with SessionLocal() as db:
                    for uid, user in results:
                        if user is None:
                            continue
                        row = db.get(User, uid)
                        # Store the actual Discord username in the leaderboard
                        # field; display names are not stable usernames.
                        username = getattr(user, "name", None)
                        display_name = username or getattr(user, "global_name", None) or "Unknown User"
                        avatar = getattr(getattr(user, "avatar", None), "key", None)
                        if row:
                            row.username = display_name
                            row.discord_username = username
                            row.avatar = avatar
                            row.profile_fetched_at = now
                        else:
                            db.add(User(
                                id=uid,
                                username=display_name,
                                discord_username=username,
                                avatar=avatar,
                                profile_fetched_at=now,
                            ))
                    db.commit()

            await asyncio.to_thread(_store)
            log.info("Leaderboard identity sync completed | checked=%d", len(candidates))
        except Exception:
            log.exception("Leaderboard identity synchronization failed")

    @tasks.loop(minutes=10)
    async def leaderboard_identity_loop(self):
        await self._sync_leaderboard_identities()

    @leaderboard_identity_loop.before_loop
    async def before_leaderboard_identity_loop(self):
        await self.wait_until_ready()

    async def setup_hook(self):
        init_db()
        register_rpg(self)
        from bot.music import setup_music
        await setup_music(self)

        from bot.games import setup as setup_games
        await setup_games(self)

        from bot.giveaway_claims import setup as setup_giveaway_claims
        setup_giveaway_claims(self)

        from bot.community import setup as setup_community
        await setup_community(self)

        from bot.order_tickets import setup as setup_order_tickets
        await setup_order_tickets(self)

        # Owner-only live bot presence control. Prefix command only; no restart required.
        @self.command(name="Status", aliases=["status"], hidden=True)
        async def _owner_status(ctx, *, value: str = ""):
            if int(OWNER_ID or 0) <= 0 or int(ctx.author.id) != int(OWNER_ID):
                return await ctx.reply("🔒 This command is restricted to the WoodsClub owner.", mention_author=False)

            raw = (value or "").strip()
            if not raw:
                return await ctx.reply(
                    "Usage: `!Status <Playing|Streaming|Listening|Watching|Competing|Online|Idle|DND|Invisible> <text>`",
                    mention_author=False,
                )

            lowered = raw.casefold()
            presence_names = {
                "online": discord.Status.online,
                "idle": discord.Status.idle,
                "dnd": discord.Status.dnd,
                "do not disturb": discord.Status.dnd,
                "donotdisturb": discord.Status.dnd,
                "invisible": discord.Status.invisible,
                "offline": discord.Status.invisible,
            }
            if lowered in presence_names:
                await self.change_presence(status=presence_names[lowered], activity=None)
                return await ctx.reply(f"✅ Bot presence changed to **{lowered.upper() if lowered == 'dnd' else lowered.title()}**.", mention_author=False)

            activity_specs = (
                ("playing", discord.ActivityType.playing, ""),
                ("streaming", discord.ActivityType.streaming, ""),
                ("listening to", discord.ActivityType.listening, ""),
                ("listening", discord.ActivityType.listening, ""),
                ("watching", discord.ActivityType.watching, ""),
                ("competing in", discord.ActivityType.competing, ""),
                ("competing", discord.ActivityType.competing, ""),
            )
            activity_type = None
            activity_name = ""
            for prefix, kind, _ in activity_specs:
                if lowered == prefix:
                    activity_type = kind
                    break
                if lowered.startswith(prefix + " "):
                    activity_type = kind
                    activity_name = raw[len(prefix):].strip()
                    break

            if activity_type is None or not activity_name:
                return await ctx.reply(
                    "❌ Invalid status. Use Playing, Streaming, Listening to, Watching, Competing in, Online, Idle, DND, or Invisible.",
                    mention_author=False,
                )

            activity = discord.Activity(type=activity_type, name=activity_name[:128])
            await self.change_presence(status=discord.Status.online, activity=activity)
            return await ctx.reply(
                f"✅ Bot activity changed to **{activity_type.name.title()}**: **{activity_name[:128]}**.",
                mention_author=False,
            )

        # Secret owner-only RPG administration. Prefix commands only; no slash command.
        @self.group(name="rpg", invoke_without_command=True, hidden=True)
        async def _secret_rpg(ctx):
            if int(ctx.author.id) != int(OWNER_ID):
                return

        @_secret_rpg.group(name="xp", invoke_without_command=True, hidden=True)
        async def _secret_rpg_xp(ctx):
            if int(ctx.author.id) != int(OWNER_ID):
                return

        @_secret_rpg_xp.command(name="add", hidden=True)
        async def _secret_rpg_xp_add(ctx, member: discord.User, amount: int):
            # Unauthorized attempts are deliberately silent.
            if int(ctx.author.id) != int(OWNER_ID):
                return
            if amount <= 0 or amount > 100_000_000:
                return await ctx.reply("XP amount must be between 1 and 100,000,000.", mention_author=False)

            def _apply_rpg_xp():
                with SessionLocal() as db:
                    player = db.get(RPGProfile, int(member.id))
                    if player is None:
                        player = RPGProfile(user_id=int(member.id), level=1, xp=0, energy=100)
                        db.add(player)
                        db.flush()
                    old_level = int(player.level or 1)
                    player.xp = int(player.xp or 0) + int(amount)
                    levels = level_up(player)
                    new_level = int(player.level)
                    remaining_xp = int(player.xp)
                    db.commit()
                    return old_level, new_level, remaining_xp, len(levels)

            try:
                old_level, new_level, remaining_xp, gained_levels = await asyncio.to_thread(_apply_rpg_xp)
            except Exception:
                log.exception("Owner RPG XP grant failed for target=%s", member.id)
                return await ctx.reply("Could not update that RPG profile. Check the bot logs.", mention_author=False)

            await ctx.reply(
                f"✅ Added **{amount:,} RPG XP** to {member.mention}.\n"
                f"Level: **{old_level} → {new_level}** • Remaining XP: **{remaining_xp:,}**"
                + (f" • Levels gained: **{gained_levels}**" if gained_levels else ""),
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )


        # Owner-only RPG level controls.
        @_secret_rpg.group(name="level", invoke_without_command=True, hidden=True)
        async def _secret_rpg_level(ctx):
            if int(ctx.author.id) != int(OWNER_ID):
                return

        @_secret_rpg_level.command(name="set", hidden=True)
        async def _secret_rpg_level_set(ctx, member: discord.User, level: int):
            if int(ctx.author.id) != int(OWNER_ID):
                return
            if not 1 <= level <= MAX_LEVEL:
                return await ctx.reply(f"RPG level must be between 1 and {MAX_LEVEL:,}.", mention_author=False)
            def _set_level():
                with SessionLocal() as db:
                    player=db.get(RPGProfile,int(member.id))
                    if player is None:
                        player=RPGProfile(user_id=int(member.id),level=1,xp=0,energy=100)
                        db.add(player);db.flush()
                    old=int(player.level or 1)
                    player.level=level
                    player.xp=0
                    db.commit()
                    return old,int(player.level)
            try:
                old,new=await asyncio.to_thread(_set_level)
            except Exception:
                log.exception("Owner RPG level set failed for target=%s",member.id)
                return await ctx.reply("Could not update that RPG profile. Check the bot logs.",mention_author=False)
            await ctx.reply(
                f"✅ Set {member.mention}'s RPG level: **{old} → {new}**. XP progress reset to **0**.",
                mention_author=False,allowed_mentions=discord.AllowedMentions.none())

        # Spawn a custom high-stat boss. Values use NUMERIC(30,0), not 64-bit integers.
        class SpawnBossView(discord.ui.View):
            def __init__(self,boss_id):
                super().__init__(timeout=None);self.boss_id=boss_id
                button=discord.ui.Button(label="Attack King",style=discord.ButtonStyle.danger,emoji="⚔️")
                button.callback=self.attack;self.add_item(button)
            async def attack(self,interaction):
                await interaction.response.defer(ephemeral=True)
                def _attack():
                    with SessionLocal() as db:
                        boss=db.get(RPGSpawnedBoss,self.boss_id)
                        if not boss or boss.status!="active":return {"error":"This boss is no longer active."}
                        player= db.get(RPGProfile,int(interaction.user.id))
                        if player is None:
                            player=RPGProfile(user_id=int(interaction.user.id),level=1,xp=0,energy=100)
                            db.add(player);db.flush()
                        from bot.rpg import stats,hit
                        max_hp,atk,pdef,spd=stats(db,player)
                        if player.boss_hp is None:player.boss_hp=max_hp
                        if player.boss_hp<=0:return {"error":"Your HP is depleted. Use /rpg rest before attacking again."}
                        if player.energy<=0:return {"error":"You have no energy. Use /rpg rest or an energy item."}
                        damage,_=hit(atk,0,min(.35,.05+spd/5000))
                        damage=max(1,int(damage))
                        # Boss King is invincible: record player damage, but never reduce boss HP.
                        boss.hp=boss.max_hp
                        row=db.query(RPGSpawnedBossDamage).filter_by(boss_id=boss.id,user_id=interaction.user.id).first()
                        if row is None:
                            row=RPGSpawnedBossDamage(boss_id=boss.id,user_id=interaction.user.id,damage=0);db.add(row)
                        row.damage+=damage
                        incoming=min(int(player.boss_hp),int(boss.attack))
                        player.boss_hp=max(0,int(player.boss_hp)-incoming)
                        player.energy=max(0,int(player.energy)-5)
                        db.commit()
                        board=db.query(RPGSpawnedBossDamage).filter_by(boss_id=boss.id).order_by(RPGSpawnedBossDamage.damage.desc()).limit(10).all()
                        return {"hp":boss.hp,"max_hp":boss.max_hp,"attack":boss.attack,"status":boss.status,
                            "damage":damage,"incoming":incoming,"player_hp":player.boss_hp,"max_player_hp":max_hp,
                            "energy":player.energy,"board":[(x.user_id,x.damage) for x in board],"name":boss.name}
                try:result=await asyncio.to_thread(_attack)
                except Exception:
                    log.exception("Spawned boss attack failed")
                    return await interaction.followup.send("Boss attack failed. Check bot logs.",ephemeral=True)
                if "error" in result:return await interaction.followup.send(result["error"],ephemeral=True)
                pct=100
                bar="█"*(pct//5)+"░"*(20-pct//5)
                embed=discord.Embed(title=f"👑 BOSS KING • {result['name']}",
                    description=f"❤️ **{result['hp']:,} / {result['max_hp']:,} HP**\n⚔️ Attack: **{result['attack']:,}**",
                    color=0xB91C1C)
                embed.add_field(name="Health",value=f"{bar} **{pct}%**",inline=False)
                lines=[]
                for rank,(uid,total) in enumerate(result["board"],1):
                    member=interaction.guild.get_member(uid) if interaction.guild else None
                    lines.append(f"**#{rank}** {member.display_name if member else f'<@{uid}>'} — **{total:,} damage**")
                embed.add_field(name="Damage leaderboard",value="\n".join(lines) if lines else "No attacks yet.",inline=False)
                embed.add_field(name="Latest attack",value=f"{interaction.user.mention} dealt **{result['damage']:,}** damage (recorded). Boss retaliated for **{result['incoming']:,} HP**.\nYour HP: **{result['player_hp']:,}/{result['max_player_hp']:,}** • Energy: **{result['energy']}/100**\n🛡️ Boss HP remains unchanged.",inline=False)
                if interaction.message:
                    await interaction.message.edit(embed=embed,view=self)
                await interaction.followup.send(f"You dealt {result['damage']:,} damage. Boss hit you for {result['incoming']:,} HP. Your HP: {result['player_hp']:,}/{result['max_player_hp']:,}.",ephemeral=True)

        spawn_group=app_commands.Group(name="spawn",description="Owner-only WoodsClub spawn controls")
        @spawn_group.command(name="boss",description="Spawn the custom Boss King")
        @app_commands.describe(name="Boss display name")
        async def _spawn_boss(interaction: discord.Interaction, name: str = "itz_notayesha_72060"):
            if int(interaction.user.id)!=int(OWNER_ID):
                return await interaction.response.send_message("You are not allowed to spawn bosses.",ephemeral=True)
            name=name.strip()[:120]
            if not name:
                return await interaction.response.send_message("Boss name cannot be empty.",ephemeral=True)
            def _create():
                with SessionLocal() as db:
                    boss=RPGSpawnedBoss(name=name,max_hp=250000000000000000000,
                        hp=250000000000000000000,attack=10000000000000,status="active",
                        created_by=int(interaction.user.id))
                    db.add(boss);db.commit();return boss.id
            try:boss_id=await asyncio.to_thread(_create)
            except Exception:
                log.exception("Boss King spawn failed")
                return await interaction.response.send_message("Could not spawn Boss King. Check bot logs.",ephemeral=True)
            hp=250000000000000000000;attack=10000000000000
            embed=discord.Embed(title=f"👑 BOSS KING • {name}",
                description=f"❤️ **{hp:,} / {hp:,} HP** • **INVINCIBLE**\n⚔️ Boss attack: **{attack:,}**\n\nEveryone can attack, but this Boss King cannot be defeated. It retaliates after every attack.",
                color=0xB91C1C)
            embed.add_field(name="Status",value="🛡️ **INVINCIBLE — HP cannot be reduced**",inline=False)
            embed.add_field(name="Damage leaderboard",value="No attacks yet. Be the first!",inline=False)
            embed.set_footer(text="WoodsClub RPG • Boss King")
            await interaction.response.send_message(embed=embed,view=SpawnBossView(boss_id))

        self.tree.add_command(spawn_group)

        self.add_view(TicketPanel())
        self.add_view(TicketControls())
        self.add_dynamic_items(TicketSelectDynamic, TicketPageDynamic)
        await self.tree.sync()
        self.reminder_loop.start()
        self.custom_command_premium_loop.start()
        ticket_call_loop.start()
        giveaway_loop.start()
        poll_loop.start()
        self.leaderboard_identity_loop.start()

        # Re-register active giveaway buttons after a bot restart.
        try:
            with SessionLocal() as db:
                active_giveaways = db.query(Giveaway).filter(Giveaway.status == "running").all()
                giveaway_data = [(row.id, row.guild_id, row.channel_id, row.message_id) for row in active_giveaways]
            for giveaway_id, guild_id, channel_id, message_id in giveaway_data:
                view = GiveawayView(giveaway_id)
                self.add_view(view, message_id=message_id)
                # Existing giveaways created before this release had no button.
                # Re-attach the new interactive view to those messages too.
                guild = self.get_guild(guild_id)
                channel = guild.get_channel(channel_id) if guild else None
                if channel:
                    try:
                        message = await channel.fetch_message(message_id)
                        await message.edit(view=view)
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        pass
        except Exception:
            log.exception("Failed to restore active giveaway buttons")

        # Restore poll buttons and close polls whose deadlines passed while offline.
        try:
            now=datetime.now(timezone.utc)
            with SessionLocal() as db:
                data=[(r.id,r.guild_id,r.channel_id,r.message_id,list(r.options or []),r.ends_at) for r in db.query(Poll).filter(Poll.active==True).all()]
            for pid,gid,cid,mid,options,end in data:
                if end and end.tzinfo is None: end=end.replace(tzinfo=timezone.utc)
                expired=bool(end and end<=now)
                if expired:
                    with SessionLocal() as db:
                        row=db.get(Poll,pid)
                        if row: row.active=False; db.commit()
                view=PollView(pid,options,disabled=expired)
                self.add_view(view,message_id=mid)
                guild=self.get_guild(gid); channel=guild.get_channel(cid) if guild else None
                if channel:
                    try:
                        message=await channel.fetch_message(mid)
                        with SessionLocal() as db:
                            row=db.get(Poll,pid)
                            if row: await message.edit(embed=_poll_embed(row,ended=not row.active),view=view)
                    except (discord.NotFound,discord.Forbidden,discord.HTTPException): pass
        except Exception:
            log.exception("Failed to restore active poll buttons")

    async def on_ready(self):
        log.info("WoodsClub online as %s | %d guilds", self.user, len(self.guilds))
        # Keep the durable server inventory synchronized so the website and
        # mobile control center can discover every guild after a bot restart.
        try:
            with SessionLocal() as db:
                for guild in self.guilds:
                    db.merge(Server(
                        id=guild.id,
                        name=guild.name,
                        owner_id=guild.owner_id or 0,
                        icon=guild.icon.key if guild.icon else None,
                    ))
                    db.merge(ServerConfig(guild_id=guild.id))
                    db.merge(SecurityConfig(guild_id=guild.id))
                db.commit()
        except Exception:
            log.exception("Server inventory synchronization failed")
        log.info("Discord intents: message_content=%s members=%s guilds=%s", self.intents.message_content, self.intents.members, self.intents.guilds)
        for guild in self.guilds:
            try:
                await _refresh_invite_cache(guild)
            except Exception:
                log.exception("Initial invite cache refresh failed guild=%s",guild.id)

        # Discord can fire on_ready() while a reconnect is still settling.
        # Never let a transient gateway reset turn into an ERROR traceback.
        try:
            if self.ws is not None and not self.is_closed():
                await self.change_presence(
                    activity=discord.Game("WoodsClub • Made by Himanshu")
                )
        except (discord.HTTPException, discord.ConnectionClosed, ConnectionError, OSError) as exc:
            log.warning("Presence update skipped during Discord reconnect: %s", exc)
        except Exception:
            log.warning("Presence update skipped because the Discord gateway is reconnecting.", exc_info=False)

    async def on_guild_join(self,guild):
        with SessionLocal() as db:
            db.merge(Server(id=guild.id,name=guild.name,owner_id=guild.owner_id or 0,icon=guild.icon.key if guild.icon else None))
            db.merge(ServerConfig(guild_id=guild.id)); db.merge(SecurityConfig(guild_id=guild.id)); db.commit()
        try:
            await _refresh_invite_cache(guild)
        except Exception:
            log.exception("Invite cache refresh failed after joining guild %s",guild.id)
        try:
            channel = guild.system_channel
            if not channel or not channel.permissions_for(guild.me).send_messages:
                channel = next((x for x in guild.text_channels if x.permissions_for(guild.me).send_messages), None)
            if channel:
                await channel.send(embed=setup_embed(guild), view=SetupView())
        except Exception:
            log.exception("Could not send WoodsClub onboarding card to guild %s", guild.id)

    async def on_invite_create(self, invite):
        # Keep invite snapshots current when admins create a new invite.
        await _refresh_invite_cache(invite.guild)

    async def on_invite_delete(self, invite):
        # Refresh after deletions so removed invite codes do not linger.
        await _refresh_invite_cache(invite.guild)

    async def on_member_join(self,member):
        inviter_id=None
        try:
            inviter_id=await _resolve_inviter(member.guild)
        except Exception:
            log.exception("Invite attribution failed guild=%s member=%s",member.guild.id,member.id)

        with SessionLocal() as db:
            db.merge(ServerMember(guild_id=member.guild.id,user_id=member.id,nickname=member.display_name,joined_at=member.joined_at))
            if inviter_id:
                previous=db.query(InviteRecord).filter_by(
                    guild_id=member.guild.id,
                    member_id=member.id,
                ).first()
                account_age=discord.utils.utcnow()-member.created_at
                is_fake=account_age<timedelta(days=30)
                db.add(InviteRecord(
                    guild_id=member.guild.id,
                    member_id=member.id,
                    inviter_id=int(inviter_id),
                    joined_at=member.joined_at or discord.utils.utcnow(),
                    is_rejoin=previous is not None,
                    is_fake=is_fake,
                ))
            c=db.get(ServerConfig,member.guild.id)
            custom_data = (c.custom_data or {}) if c else {}
            welcome_manager_id = custom_data.get("welcome_manager_id")
            welcome_premium = bool(
                c and c.welcome_embed and (
                    not str(welcome_manager_id or "").isdigit()
                    or _premium_active_db(db, int(welcome_manager_id))
                )
            )
            db.commit()
        ai_welcome = None
        try:
            ai_welcome = await welcome_assistant(member)
        except Exception:
            log.exception("FRIDAY welcome assistant failed in guild %s", member.guild.id)

        # If FRIDAY Welcome Assistant is enabled, it replaces the normal
        # welcome message. Otherwise the existing WoodsClub welcome is used.
        if ai_welcome:
            ai_channel, ai_text = ai_welcome
            if ai_text:
                await ai_channel.send(
                    ai_text,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
        elif c and c.welcome_enabled and c.welcome_channel:
            ch=member.guild.get_channel(c.welcome_channel)
            if ch:
                e_data = (c.welcome_embed or {}) if welcome_premium else {}

                # Expand placeholders in free text and Premium embed fields.
                joined_at = member.joined_at or discord.utils.utcnow()
                placeholder_values = {
                    "{mention}": member.mention,
                    "{user}": member.display_name,
                    "{server}": member.guild.name,
                    "{server_join_date}": discord.utils.format_dt(joined_at, style="D"),
                }

                def format_welcome(value):
                    text = str(value or "")
                    for placeholder, replacement in placeholder_values.items():
                        text = text.replace(placeholder, replacement)
                    return text

                message_description = format_welcome(c.welcome_message)
                if welcome_premium:
                    embed_title = format_welcome(e_data.get("title") or "Welcome to WoodsClub")
                    embed_description = format_welcome(e_data.get("description") or message_description)
                    embed_footer = format_welcome(e_data.get("footer") or "WoodsClub • Made by Himanshu")
                    try:
                        embed_color = discord.Color.from_str(e_data.get("color", "#D4AF37"))
                    except (ValueError, TypeError):
                        embed_color = discord.Color.gold()
                    embed = discord.Embed(title=embed_title, description=embed_description, color=embed_color)
                    if e_data.get("thumbnail"):
                        embed.set_thumbnail(url=format_welcome(e_data["thumbnail"]))
                    if e_data.get("image"):
                        embed.set_image(url=format_welcome(e_data["image"]))
                    embed.set_footer(text=embed_footer)
                    await ch.send(embed=embed, allowed_mentions=discord.AllowedMentions(users=[member]))
                else:
                    await ch.send(message_description, allowed_mentions=discord.AllowedMentions(users=[member]))

    async def on_member_remove(self,member):
        with SessionLocal() as db:
            latest=db.query(InviteRecord).filter_by(
                guild_id=member.guild.id,
                member_id=member.id,
                left_at=None,
            ).order_by(InviteRecord.joined_at.desc()).first()
            if latest:
                latest.left_at=datetime.now(timezone.utc)
            c=db.get(ServerConfig,member.guild.id)
            custom_data = (c.custom_data or {}) if c else {}
            leave_manager_id = custom_data.get("leave_manager_id")
            leave_premium = bool(
                c and c.leave_embed and (
                    not str(leave_manager_id or "").isdigit()
                    or _premium_active_db(db, int(leave_manager_id))
                )
            )
            db.commit()
        if c and c.leave_enabled and c.leave_channel:
            ch=member.guild.get_channel(c.leave_channel)
            if ch:
                joined_at = member.joined_at or discord.utils.utcnow()
                values = {
                    "{mention}": member.display_name,
                    "{user}": member.display_name,
                    "{server}": member.guild.name,
                    "{server_join_date}": discord.utils.format_dt(joined_at, style="D"),
                }
                def format_leave(value):
                    result = str(value or "")
                    for placeholder, replacement in values.items():
                        result = result.replace(placeholder, replacement)
                    return result
                description = format_leave(c.leave_message)
                if leave_premium:
                    data = c.leave_embed or {}
                    try:
                        leave_color = discord.Color.from_str(data.get("color", "#F43F5E"))
                    except (ValueError, TypeError):
                        leave_color = discord.Color.red()
                    embed = discord.Embed(
                        title=format_leave(data.get("title") or "Member left"),
                        description=format_leave(data.get("description") or description),
                        color=leave_color,
                    )
                    if data.get("thumbnail"):
                        embed.set_thumbnail(url=format_leave(data["thumbnail"]))
                    if data.get("image"):
                        embed.set_image(url=format_leave(data["image"]))
                    embed.set_footer(text=format_leave(data.get("footer") or "WoodsClub • Made by Himanshu"))
                    await ch.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
                else:
                    await ch.send(description, allowed_mentions=discord.AllowedMentions.none())

    def _message_db_state(self, guild_id, user_id, content):
        """Perform all synchronous per-message database work off the Discord loop."""
        with SessionLocal() as db:
            cfg = db.get(ServerConfig, guild_id)
            sec = db.get(SecurityConfig, guild_id)
            automod = bool(cfg and cfg.automod_enabled)
            anti_spam = bool(cfg and cfg.anti_spam)
            anti_links = bool(cfg and cfg.anti_links)
            invite_filter = bool(sec and sec.invite_filter)
            mention_limit = int(sec.mention_limit if sec else 5)
            blocked_words = [str(x).lower() for x in (sec.word_filter if sec else [])]

            custom_response = None
            if content.startswith("!") and len(content) > 1:
                trigger = content[1:].split()[0].lower()
                custom = db.query(CustomCommand).filter_by(
                    guild_id=guild_id,
                    trigger=trigger,
                    enabled=True,
                ).first()
                if custom:
                    creator = db.get(PremiumUser, custom.created_by) if custom.created_by else None
                    creator_active = False
                    if creator and creator.expires_at:
                        expires_at = creator.expires_at
                        if expires_at.tzinfo is None:
                            expires_at = expires_at.replace(tzinfo=timezone.utc)
                        else:
                            expires_at = expires_at.astimezone(timezone.utc)
                        creator_active = expires_at > datetime.now(timezone.utc)
                    if not creator_active:
                        custom.enabled = False
                        db.commit()
                    else:
                        custom_response = custom.response
                        db.add(AnalyticsEvent(
                            guild_id=guild_id,
                            user_id=user_id,
                            event="custom_command",
                        ))

            server_level_result=None
            if cfg and (cfg.custom_data or {}).get("xp_enabled", True):
                data=dict(cfg.custom_data or {})
                p=db.get(LevelProfile,(guild_id,user_id))
                if not p:
                    p=LevelProfile(guild_id=guild_id,user_id=user_id)
                    db.add(p)
                old_level=max(1,int(p.level or 1))
                try:
                    xp_gain=max(1,min(int(data.get("xp_per_message",10)),1000))
                except (TypeError,ValueError):
                    xp_gain=10
                p.xp=int(p.xp or 0)+xp_gain
                p.messages=int(p.messages or 0)+1
                p.level=max(1,1+p.xp//100)
                new_level=int(p.level)
                if new_level>old_level:
                    rewards=data.get("level_role_rewards",[])
                    if not isinstance(rewards,list): rewards=[]
                    premium=_premium_active_db(db,data.get("levels_manager_id") or 0)
                    active_rewards=rewards[:20 if premium else 10]
                    crossed=[]
                    for item in active_rewards:
                        if not isinstance(item,dict): continue
                        try:
                            reward_level=int(item.get("level",0)); role_id=int(item.get("role_id",0))
                        except (TypeError,ValueError):
                            continue
                        if role_id and old_level<reward_level<=new_level:
                            crossed.append(role_id)
                    channel_id=data.get("level_channel")
                    try: channel_id=int(channel_id) if channel_id else None
                    except (TypeError,ValueError): channel_id=None
                    server_level_result={
                        "old_level":old_level,
                        "new_level":new_level,
                        "xp":int(p.xp),
                        "role_ids":crossed,
                        "channel_id":channel_id,
                        "message":str(data.get("level_message") or "🎉 {mention} reached **Level {level}** in {server}!"),
                        "dm":bool(premium and data.get("level_dm")),
                    }

            db.commit()

        return automod, anti_spam, anti_links, invite_filter, mention_limit, blocked_words, custom_response, server_level_result


    async def on_message(self,message):
        if message.author.bot:return
        if message.guild:
            try:
                (
                    automod,
                    anti_spam,
                    anti_links,
                    invite_filter,
                    mention_limit,
                    blocked_words,
                    custom_response,
                    server_level_result,
                ) = await asyncio.to_thread(
                    self._message_db_state,
                    message.guild.id,
                    message.author.id,
                    message.content,
                )

                content_lower = message.content.lower()
                blocked = any(word and word in content_lower for word in blocked_words)
                blocked = blocked or (invite_filter and ("discord.gg/" in content_lower or "discord.com/invite/" in content_lower))
                blocked = blocked or (anti_links and re.search(r"https?://", content_lower) is not None)
                try:
                    order_link = await asyncio.to_thread(
                        _attach_website_order_sync,
                        message.guild.id,
                        message.channel.id,
                        message.author.id,
                        message.content,
                    )
                    if order_link:
                        state = order_link.get("status")
                        if state == "linked":
                            await message.channel.send(
                                f"✅ **Website order linked:** {order_link['order_id']}\n"
                                f"**Service:** {order_link['service_name']}\n"
                                f"**Project:** {order_link['project_title']}\n"
                                "The WoodsClub team can now review your order details.",
                                allowed_mentions=discord.AllowedMentions.none(),
                            )
                        elif state == "unlinked":
                            await message.channel.send(
                                "To verify this website order, first connect your Discord account to your WoodsClub website account, then post the order reference again.",
                                allowed_mentions=discord.AllowedMentions.none(),
                            )
                        elif state == "not_owner":
                            await message.channel.send(
                                "That order is linked to a different WoodsClub account. Use the Discord account connected to the account that created the order.",
                                allowed_mentions=discord.AllowedMentions.none(),
                            )
                        elif state == "linked_elsewhere":
                            await message.channel.send(
                                "That order is already attached to another Discord ticket. Please continue in the existing ticket.",
                                allowed_mentions=discord.AllowedMentions.none(),
                            )
                except Exception:
                    log.exception("Website order ticket linking failed guild=%s channel=%s", message.guild.id, message.channel.id)

                now_ts = datetime.now(timezone.utc).timestamp()
                key = (message.guild.id, message.author.id)
                q = _spam_tracker[key]
                while q and now_ts - q[0] > 8:
                    q.popleft()
                q.append(now_ts)
                spam = anti_spam and len(q) >= 6
                mass_mention = mention_limit > 0 and len(message.mentions) >= mention_limit

                if automod and (blocked or spam or mass_mention):
                    try:
                        await message.delete(reason="WoodsClub AutoMod")
                    except discord.HTTPException:
                        pass
                    log.info(
                        "AutoMod action guild=%s user=%s reason=%s",
                        message.guild.id,
                        message.author.id,
                        "blocked-content" if blocked else "spam" if spam else "mention-limit",
                    )
                    return

                # The dedicated WoodsClub AI Help channel bypasses FRIDAY's
                # premium features and answers only WoodsClub-related questions.
                if message.guild.id == AI_HELP_GUILD_ID and message.channel.id == AI_HELP_CHANNEL_ID:
                    try:
                        helper_answer = await handle_woodsclub_helper(message, self.tree.get_commands())
                        if helper_answer:
                            # Long factual catalogues (all mobs / all shop items)
                            # are sent in safe Discord-sized chunks, never silently truncated.
                            remaining = str(helper_answer)
                            chunks = []
                            while remaining:
                                if len(remaining) <= 1900:
                                    chunks.append(remaining)
                                    break
                                cut = remaining.rfind("\n", 0, 1900)
                                if cut < 500:
                                    cut = 1900
                                chunks.append(remaining[:cut])
                                remaining = remaining[cut:].lstrip("\n")
                            if chunks:
                                await message.reply(
                                    chunks[0],
                                    mention_author=False,
                                    allowed_mentions=discord.AllowedMentions.none(),
                                )
                                for chunk in chunks[1:]:
                                    await message.channel.send(
                                        chunk,
                                        allowed_mentions=discord.AllowedMentions.none(),
                                    )
                    except Exception:
                        log.exception("WoodsClub AI Helper failed")
                        await message.reply(
                            "I'm temporarily unable to answer. Please try again shortly.",
                            mention_author=False,
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                    await self.process_commands(message)
                    return

                try:
                    await award_phase1_xp(message)
                except Exception:
                    log.exception("Global progression update failed")

                try:
                    await _announce_server_level(message.guild,message.author,message.channel,server_level_result)
                except Exception:
                    log.exception("Server level-up processing failed")

                if custom_response:
                    response=custom_response.replace("{user}",message.author.mention).replace("{server}",message.guild.name)
                    await message.channel.send(response)

            except Exception:
                log.exception("WoodsClub message database work failed")

        try:
            # SQLAlchemy uses a synchronous driver. Never let a PostgreSQL
            # connection checkout/query block Discord's heartbeat thread.
            def _load_ai_config():
                if not message.guild:
                    return None
                with SessionLocal() as db:
                    return db.get(AIConfig, message.guild.id)
            ai_cfg = await asyncio.to_thread(_load_ai_config)
            answer = await handle_message(message, ai_cfg)
            if answer:
                await message.channel.send(
                    answer,
                    reference=message,
                    mention_author=False,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            suggestion = await moderation_suggestion(message)
            if suggestion:
                mod_channel, mod_text = suggestion
                if mod_text:
                    await mod_channel.send("🤖 **FRIDAY Moderation Suggestion**\n" + mod_text)
        except Exception:
            log.exception(
                "FRIDAY AI message handler failed | guild=%s channel=%s user=%s",
                getattr(message.guild, "id", None),
                getattr(message.channel, "id", None),
                getattr(message.author, "id", None),
            )
        await self.process_commands(message)

    @tasks.loop(seconds=60)
    async def custom_command_premium_loop(self):
        # Premium is user-based. When a creator expires, disable every custom
        # command that creator added, across every server.
        now=datetime.now(timezone.utc)

        def _expire_custom_commands():
            with SessionLocal() as db:
                expired_ids=[]
                for row in db.query(PremiumUser).all():
                    expires_at=row.expires_at
                    if not expires_at:
                        expired_ids.append(row.user_id)
                        continue
                    if expires_at.tzinfo is None:
                        expires_at=expires_at.replace(tzinfo=timezone.utc)
                    else:
                        expires_at=expires_at.astimezone(timezone.utc)
                    if expires_at <= now:
                        expired_ids.append(row.user_id)

                if expired_ids:
                    db.query(CustomCommand).filter(
                        CustomCommand.created_by.in_(expired_ids),
                        CustomCommand.enabled == True,
                    ).update({CustomCommand.enabled: False}, synchronize_session=False)
                    db.commit()

        await asyncio.to_thread(_expire_custom_commands)

    @custom_command_premium_loop.before_loop
    async def before_custom_command_premium_loop(self):
        await self.wait_until_ready()


    @tasks.loop(seconds=30)
    async def reminder_loop(self):
        now = datetime.now(timezone.utc)

        def _load_due():
            with SessionLocal() as db:
                rows = db.query(Reminder).filter(
                    Reminder.sent == False,
                    Reminder.remind_at <= now,
                ).limit(50).all()
                return [(row.id, int(row.user_id), row.message) for row in rows]

        try:
            rows = await asyncio.to_thread(_load_due)
        except Exception:
            log.exception("Reminder loop database read failed; will retry next cycle")
            return

        for reminder_id, user_id, message in rows:
            user = self.get_user(user_id)
            delivered = False
            if user:
                try:
                    await user.send(f"⏰ **WoodsClub reminder**\n{message}")
                    delivered = True
                except discord.HTTPException:
                    log.warning("Could not deliver reminder %s to user %s", reminder_id, user_id)

            def _mark_processed():
                with SessionLocal() as db:
                    fresh = db.get(Reminder, reminder_id)
                    if fresh:
                        fresh.sent = True
                        db.commit()

            try:
                await asyncio.to_thread(_mark_processed)
            except Exception:
                log.exception("Could not mark reminder %s as processed", reminder_id)

bot=WoodsBot()

async def send_interaction(interaction, *args, **kwargs):
    """Send through the correct interaction endpoint after an optional defer."""
    if interaction.response.is_done():
        return await interaction.followup.send(*args, **kwargs)
    return await interaction.response.send_message(*args, **kwargs)


def _friendly_command_error(error):
    original = getattr(error, "original", error)
    name = original.__class__.__name__
    if name in {"MissingPermissions", "MissingRole", "MissingAnyRole", "NoPrivateMessage"}:
        return "🔒 You do not have permission to use this command here."
    if name in {"TransformerError", "CommandSignatureMismatch"}:
        return "⚠️ One of the command options was invalid. Please check the command arguments."
    if name in {"NotFound", "Forbidden"}:
        return "⚠️ Discord denied that action. Please check the bot's permissions and the target."
    if name in {"IntegrityError", "UniqueViolation"}:
        return "⚠️ A database consistency issue was detected. Please try the command again."
    return "⚠️ WoodsClub could not complete that command right now. Please try again."


@bot.tree.error
async def woodsclub_app_command_error(interaction, error):
    command = getattr(getattr(interaction, "command", None), "qualified_name", "unknown")
    original = getattr(error, "original", error)
    log.error(
        "Application command failed command=%s guild=%s user=%s: %s",
        command,
        getattr(interaction.guild, "id", None),
        getattr(interaction.user, "id", None),
        original,
        exc_info=(type(original), original, getattr(original, "__traceback__", None)),
    )
    try:
        await send_interaction(interaction, _friendly_command_error(error), ephemeral=True)
    except (discord.HTTPException, discord.NotFound):
        pass


def guild_only():
    return app_commands.guild_only()

@bot.tree.command(name="setup",description="Open the WoodsClub setup and onboarding guide")
@guild_only()
async def setup_cmd(interaction):
    await interaction.response.defer(ephemeral=True)
    await interaction.followup.send(embed=setup_embed(interaction.guild), view=SetupView(), ephemeral=True)


@bot.tree.command(name="help",description="Show WoodsClub features")
async def help_cmd(interaction):
    await interaction.response.defer()
    e=discord.Embed(title="WoodsClub",description="Premium community infrastructure. Configure your server from the website.",color=0x8b5cf6)
    e.add_field(name="Community",value="/balance /bank /bank history /deposit /withdraw /daily /weekly /work /pay /shop /inventory /rank /leaderboard /level-leaderboard /global-leaderboard /globalxp",inline=False)
    e.add_field(name="⚔️ RPG",value="/hunt • /rpg profile • /rpg hunt • /rpg battle • /inventory • /rpg equipment • /rpg equip • /rpg forge • /rpg sell • /rpg skills • /rpg quests • /rpg boss • /leaderboard (select category)",inline=False)
    e.add_field(name="Moderation",value="/warn /warnings /timeout /untimeout /kick /ban /unban /purge",inline=False)
    e.add_field(name="Management",value=f"Server configuration is website-first: {WOODSCLUB_WEB}\nUse /setup anytime for the onboarding card.",inline=False)
    e.add_field(name="Resources",value=f"[📚 Documentation]({WOODSCLUB_DOCS}) • [🛡️ Support]({WOODSCLUB_SUPPORT}) • [◉ Status]({WOODSCLUB_STATUS})",inline=False)
    e.set_footer(text="WoodsClub • Made by Himanshu")
    await send_interaction(interaction,embed=e,ephemeral=True)

@bot.tree.command(name="ping",description="Check WoodsClub latency")
async def ping(interaction):
    await interaction.response.defer()
    await send_interaction(interaction,f"🏓 {round(bot.latency*1000)}ms")

@bot.tree.command(name="balance",description="View your global WoodsClub wallet")
async def balance(interaction):
    await interaction.response.defer()

    def _load_balance():
        with SessionLocal() as db:
            a = account(db, interaction.user.id)
            result = (int(a.balance or 0), int(a.bank or 0))
            db.commit()
            return result

    try:
        wallet, bank = await asyncio.to_thread(_load_balance)
    except Exception:
        log.exception("Balance lookup failed for user %s", interaction.user.id)
        return await send_interaction(interaction, "⚠️ Your balance could not be loaded right now. Please try again.", ephemeral=True)

    embed = discord.Embed(
        title="💰 WoodsClub Wallet",
        description="Your global WoodsClub currency balance.",
        color=0x8B5CF6,
    )
    embed.add_field(name="💵 Wallet", value=f"**{money(wallet)}**", inline=True)
    embed.add_field(name="🏦 Bank", value=f"**{money(bank)}**", inline=True)
    embed.add_field(name="💎 Total", value=f"**{money(wallet + bank)}**", inline=False)
    embed.set_footer(text="WoodsClub Economy • Made by Himanshu")
    await send_interaction(interaction, embed=embed)

bank_group=app_commands.Group(name="bank",description="View your WoodsClub bank and bank history")

@bank_group.command(name="history",description="View your recent bank transactions")
async def bank_history(interaction):
    await interaction.response.defer()
    with SessionLocal() as db:
        account_row=account(db,interaction.user.id)
        rows=db.query(BankTransaction).filter_by(user_id=interaction.user.id).order_by(
            BankTransaction.created_at.desc(),BankTransaction.id.desc()
        ).limit(10).all()
        db.commit()

    embed=bank_embed(
        "🏦 WoodsClub Bank History",
        f"Current bank balance: **{money(account_row.bank)}**",
    )
    if not rows:
        embed.description += "\n\nNo bank transactions yet."
    else:
        for row in rows:
            if row.transaction_type=="deposit":
                icon="📥"
                label="Deposit"
            else:
                icon="📤"
                label="Withdrawal"
            embed.add_field(
                name=f"{icon} {label} • {money(row.amount)}",
                value=f"Balance after: **{money(row.balance_after)}** • <t:{int(row.created_at.timestamp())}:R>",
                inline=False,
            )
    await send_interaction(interaction,embed=embed)

bot.tree.add_command(bank_group)

@bot.tree.command(name="deposit",description="Deposit WC from your wallet into your bank")
@app_commands.describe(amount="Amount of WC to deposit")
async def deposit(interaction,amount:int):
    await interaction.response.defer()
    if amount<=0:
        return await send_interaction(interaction,"⚠️ The deposit amount must be greater than 0 WC.",ephemeral=True)

    with SessionLocal() as db:
        a=db.query(EconomyAccount).filter(EconomyAccount.user_id==interaction.user.id).with_for_update().first()
        if not a:
            a=EconomyAccount(user_id=interaction.user.id,balance=0,bank=0)
            db.add(a)
            db.flush()
        if a.balance<amount:
            return await send_interaction(
                interaction,
                f"⚠️ You only have **{money(a.balance)}** in your wallet. You cannot deposit **{money(amount)}**.",
                ephemeral=True,
            )
        a.balance-=amount
        a.bank+=amount
        db.add(BankTransaction(
            user_id=interaction.user.id,
            transaction_type="deposit",
            amount=amount,
            balance_after=a.bank,
        ))
        db.commit()
        wallet_now=a.balance
        bank_now=a.bank

    embed=bank_embed("📥 Deposit Successful",f"You deposited **{money(amount)}** into your WoodsClub bank.",0x22C55E)
    embed.add_field(name="💵 Wallet",value=f"**{money(wallet_now)}**",inline=True)
    embed.add_field(name="🏦 Bank",value=f"**{money(bank_now)}**",inline=True)
    embed.set_footer(text="WoodsClub Bank • Made by Himanshu")
    await send_interaction(interaction,embed=embed)

@bot.tree.command(name="withdraw",description="Withdraw WC from your bank into your wallet")
@app_commands.describe(amount="Amount of WC to withdraw")
async def withdraw(interaction,amount:int):
    await interaction.response.defer()
    if amount<=0:
        return await send_interaction(interaction,"⚠️ The withdrawal amount must be greater than 0 WC.",ephemeral=True)

    with SessionLocal() as db:
        a=db.query(EconomyAccount).filter(EconomyAccount.user_id==interaction.user.id).with_for_update().first()
        if not a:
            a=EconomyAccount(user_id=interaction.user.id,balance=0,bank=0)
            db.add(a)
            db.flush()
        if a.bank<amount:
            return await send_interaction(
                interaction,
                f"⚠️ You only have **{money(a.bank)}** in your bank. You cannot withdraw **{money(amount)}**.",
                ephemeral=True,
            )
        a.bank-=amount
        a.balance+=amount
        db.add(BankTransaction(
            user_id=interaction.user.id,
            transaction_type="withdraw",
            amount=amount,
            balance_after=a.bank,
        ))
        db.commit()
        wallet_now=a.balance
        bank_now=a.bank

    embed=bank_embed("📤 Withdrawal Successful",f"You withdrew **{money(amount)}** from your WoodsClub bank.",0x3B82F6)
    embed.add_field(name="🏦 Bank",value=f"**{money(bank_now)}**",inline=True)
    embed.add_field(name="💵 Wallet",value=f"**{money(wallet_now)}**",inline=True)
    embed.set_footer(text="WoodsClub Bank • Made by Himanshu")
    await send_interaction(interaction,embed=embed)

@bot.tree.command(name="daily",description="Claim your global daily reward and build your streak")
async def daily(interaction):
    await interaction.response.defer()
    with SessionLocal() as db:
        a=account(db,interaction.user.id); now=datetime.now(timezone.utc); s=db.get(DailyStreak,interaction.user.id)
        if a.last_daily and now-a.last_daily<timedelta(hours=24):
            remaining=int((timedelta(hours=24)-(now-a.last_daily)).total_seconds())
            return await send_interaction(interaction,f"⏳ Daily is ready in {cooldown_text(max(1,remaining))}.",ephemeral=True)
        if not s:
            s=DailyStreak(user_id=interaction.user.id,streak=0,best_streak=0); db.add(s)
        if s.last_claim and now-s.last_claim<=timedelta(hours=48): s.streak+=1
        else: s.streak=1
        s.best_streak=max(s.best_streak,s.streak)
        reward=random.randint(250,500)+min(s.streak,30)*50
        if s.streak%7==0: reward+=2500
        a.balance+=reward; a.last_daily=now; s.last_claim=now; db.commit()
        balance_now=a.balance; streak_now=s.streak
    bonus=" 🎉 7-day milestone bonus included!" if streak_now%7==0 else ""
    await send_interaction(interaction,f"🔥 **Daily Streak: {streak_now} days**\n✨ You received **{money(reward)}**.{bonus}\nGlobal balance: **{money(balance_now)}**")

@bot.tree.command(name="weekly",description="Claim your global weekly reward")
async def weekly(interaction):
    await interaction.response.defer()
    with SessionLocal() as db:
        a=account(db,interaction.user.id); now=datetime.now(timezone.utc)
        if a.last_weekly and now-a.last_weekly<timedelta(days=7): return await send_interaction(interaction,"⏳ Your weekly reward is still cooling down.",ephemeral=True)
        reward=random.randint(1500,3000); a.balance+=reward; a.last_weekly=now; db.commit()
    await send_interaction(interaction,f"🌟 You received **{money(reward)}**.")

@bot.tree.command(name="work",description="Work for global currency")
async def work(interaction):
    await interaction.response.defer()
    with SessionLocal() as db:
        a=account(db,interaction.user.id); now=datetime.now(timezone.utc)
        if a.last_work and now-a.last_work<timedelta(hours=1): return await send_interaction(interaction,"⏳ You can work again in about an hour.",ephemeral=True)
        reward=random.randint(80,220); a.balance+=reward; a.last_work=now; db.commit()
    await send_interaction(interaction,f"🧰 You worked and earned **{money(reward)}**.")

@bot.tree.command(name="pay",description="Pay another user from your global wallet")
@app_commands.describe(user="Recipient",amount="Amount")
async def pay(interaction,user:discord.User,amount:int):
    await interaction.response.defer()
    if amount<=0:return await send_interaction(interaction,"Amount must be positive.",ephemeral=True)
    def _transfer():
        with SessionLocal() as db:
            a=account(db,interaction.user.id); b=account(db,user.id)
            if a.balance<amount:
                return False
            a.balance-=amount; b.balance+=amount; db.commit()
            return True
    paid=await asyncio.to_thread(_transfer)
    if not paid:
        return await send_interaction(interaction,"You do not have enough global currency.",ephemeral=True)
    await send_interaction(interaction,f"💸 {interaction.user.mention} paid {user.mention} **{money(amount)}**.")

HUNGER_MAX=100
HUNGER_DECAY_PER_HOUR=5
def _hunger_state(db,user_id):
    state=db.get(HungerState,user_id)
    if not state:
        state=HungerState(user_id=user_id,hunger=HUNGER_MAX,updated_at=datetime.now(timezone.utc)); db.add(state); db.flush()
    now=datetime.now(timezone.utc); updated=state.updated_at or now
    hours=max(0,int((now-updated).total_seconds()//3600))
    if hours>0:
        state.hunger=max(0,int(state.hunger or HUNGER_MAX)-hours*HUNGER_DECAY_PER_HOUR); state.updated_at=now
    return state

async def _eat_food(interaction,item_id):
    await interaction.response.defer(ephemeral=True)
    try:
        with SessionLocal() as db:
            inv=db.query(InventoryItem).filter_by(user_id=interaction.user.id,item_id=int(item_id)).with_for_update().first(); item=db.get(ShopItem,int(item_id))
            if not inv or not item or (item.category or "other")!="food": return await interaction.followup.send("That food is not in your inventory.",ephemeral=True)
            state=_hunger_state(db,interaction.user.id)
            if state.hunger>=HUNGER_MAX:return await interaction.followup.send("🍽️ Your stomach is full. You are not hungry right now.",ephemeral=True)
            restore=max(0,min(HUNGER_MAX,int(item.food_restore or 0)))
            if restore<=0:return await interaction.followup.send("This food cannot restore hunger yet.",ephemeral=True)
            before=state.hunger; state.hunger=min(HUNGER_MAX,before+restore); state.updated_at=datetime.now(timezone.utc)
            inv.quantity-=1
            if inv.quantity<=0:db.delete(inv)
            db.commit(); after=state.hunger
        await interaction.followup.send(f"🍴 You ate **{item.name}**. Hunger: **{before}% → {after}%**.",ephemeral=True)
    except Exception:
        log.exception("Food consumption failed"); await interaction.followup.send("⚠️ Food could not be consumed right now.",ephemeral=True)

class FoodSelect(discord.ui.Select):
    def __init__(self,foods):
        super().__init__(placeholder="Select food to eat…",options=[discord.SelectOption(label=f"{x['name'][:80]} ×{x['quantity']}",description=f"+{x['restore']} hunger",value=str(x['id'])) for x in foods[:25]],min_values=1,max_values=1)
    async def callback(self,interaction): await _eat_food(interaction,int(self.values[0]))
class FeedView(discord.ui.View):
    def __init__(self,foods): super().__init__(timeout=120); self.add_item(FoodSelect(foods))

class BattleBetModal(discord.ui.Modal,title="WoodsClub Battle Bet"):
    bet=discord.ui.TextInput(label="Bet in WC (minimum 1000)",placeholder="1000",required=True,max_length=12)
    def __init__(self,challenger_id,opponent_id): super().__init__(); self.challenger_id=challenger_id; self.opponent_id=opponent_id
    async def on_submit(self,interaction):
        if interaction.user.id!=self.challenger_id:return await interaction.response.send_message("Only the challenger can set this bet.",ephemeral=True)
        try:amount=int(str(self.bet.value).strip())
        except ValueError:return await interaction.response.send_message("Enter a valid whole-number WC bet.",ephemeral=True)
        if amount<1000:return await interaction.response.send_message("The minimum battle bet is **1,000 WC**.",ephemeral=True)
        with SessionLocal() as db:
            a=account(db,self.challenger_id); b=account(db,self.opponent_id)
            if a.balance<amount:return await interaction.response.send_message(f"You need **{money(amount-a.balance)}** more WC.",ephemeral=True)
            if b.balance<amount:return await interaction.response.send_message("The invited player does not have enough WC for this bet.",ephemeral=True)
            battle=Battle(challenger_id=self.challenger_id,opponent_id=self.opponent_id,bet=amount,status="pending",expires_at=datetime.now(timezone.utc)+timedelta(minutes=2)); db.add(battle); db.commit(); bid=battle.id
        await interaction.response.send_message(f"⚔️ **Battle invitation**\n<@{self.challenger_id}> challenged <@{self.opponent_id}>.\nBet: **{money(amount)} WC each** • Prize pool: **{money(amount*2)} WC**\nThe invited player has 2 minutes to respond.",view=BattleInviteView(bid,self.challenger_id,self.opponent_id))

class BattleUserSelect(discord.ui.UserSelect):
    def __init__(self,parent):super().__init__(placeholder="Choose a player to invite…",min_values=1,max_values=1);self.parent_view=parent
    async def callback(self,interaction):
        if interaction.user.id!=self.parent_view.author_id:return await interaction.response.send_message("Only the battle starter can choose the opponent.",ephemeral=True)
        u=self.values[0]
        if u.id==interaction.user.id:return await interaction.response.send_message("You cannot battle yourself.",ephemeral=True)
        self.parent_view.target_id=u.id;await interaction.response.send_message(f"Selected **{u.display_name}**. Press **Set Bet**.",ephemeral=True)

class BattleTargetView(discord.ui.View):
    def __init__(self,author_id):super().__init__(timeout=120);self.author_id=author_id;self.target_id=None;self.add_item(BattleUserSelect(self));b=discord.ui.Button(label="Set Bet",style=discord.ButtonStyle.primary,emoji="⚔️");b.callback=self.set_bet;self.add_item(b)
    async def set_bet(self,interaction):
        if interaction.user.id!=self.author_id:return await interaction.response.send_message("Only the battle starter can use this.",ephemeral=True)
        if not self.target_id:return await interaction.response.send_message("Select a player first.",ephemeral=True)
        await interaction.response.send_modal(BattleBetModal(self.author_id,self.target_id))

class BattleInviteView(discord.ui.View):
    def __init__(self,battle_id,challenger_id,opponent_id):
        super().__init__(timeout=125);self.battle_id=battle_id;self.challenger_id=challenger_id;self.opponent_id=opponent_id
        a=discord.ui.Button(label="Accept Battle",style=discord.ButtonStyle.success,emoji="⚔️");d=discord.ui.Button(label="Decline",style=discord.ButtonStyle.danger,emoji="✖");a.callback=self.accept;d.callback=self.decline;self.add_item(a);self.add_item(d)
    async def decline(self,interaction):
        if interaction.user.id!=self.opponent_id:return await interaction.response.send_message("Only the invited player can decline this battle.",ephemeral=True)
        with SessionLocal() as db:
            row=db.get(Battle,self.battle_id)
            if not row or row.status!="pending":return await interaction.response.send_message("This battle is no longer pending.",ephemeral=True)
            row.status="cancelled";db.commit()
        await interaction.response.edit_message(content="⚔️ Battle invitation declined.",view=None)
    async def accept(self,interaction):
        if interaction.user.id!=self.opponent_id:return await interaction.response.send_message("Only the invited player can accept this battle.",ephemeral=True)
        try:
            with SessionLocal() as db:
                row=db.query(Battle).filter_by(id=self.battle_id).with_for_update().first();now=datetime.now(timezone.utc)
                if not row or row.status!="pending":return await interaction.response.send_message("This battle is no longer pending.",ephemeral=True)
                if row.expires_at and row.expires_at<now:row.status="cancelled";db.commit();return await interaction.response.send_message("This battle invitation expired.",ephemeral=True)
                a=db.query(EconomyAccount).filter_by(user_id=row.challenger_id).with_for_update().first();b=db.query(EconomyAccount).filter_by(user_id=row.opponent_id).with_for_update().first()
                if not a or a.balance<row.bet:return await interaction.response.send_message("The challenger no longer has enough WC.",ephemeral=True)
                if not b or b.balance<row.bet:return await interaction.response.send_message("You no longer have enough WC.",ephemeral=True)
                a.balance-=row.bet;b.balance-=row.bet;winner_id=random.choice([row.challenger_id,row.opponent_id]);db.get(EconomyAccount,winner_id).balance+=row.bet*2;row.status="completed";row.winner_id=winner_id;db.commit();bet=row.bet
            await interaction.response.edit_message(content=f"⚔️ **Battle complete!**\nWinner: <@{winner_id}>\nBoth players paid **{money(bet)} WC**.\nPrize pool: **{money(bet*2)} WC**.",view=None)
        except Exception:
            log.exception("Battle resolution failed");await interaction.response.send_message("⚠️ The battle could not be completed. No bet was charged.",ephemeral=True)

class InventoryView(discord.ui.View):
    def __init__(self,user_id):
        super().__init__(timeout=120);self.user_id=user_id
        f=discord.ui.Button(label="Feed",style=discord.ButtonStyle.success,emoji="🍖");b=discord.ui.Button(label="Battle",style=discord.ButtonStyle.primary,emoji="⚔️");f.callback=self.feed;b.callback=self.battle;self.add_item(f);self.add_item(b)
    async def feed(self,interaction):
        if interaction.user.id!=self.user_id:
            return await interaction.response.send_message("This inventory belongs to another player.",ephemeral=True)
        # Acknowledge the component interaction immediately. Database reads can
        # take longer than Discord's 3-second initial-response deadline.
        await interaction.response.defer(ephemeral=True,thinking=True)
        def load_foods():
            with SessionLocal() as db:
                state=_hunger_state(db,self.user_id)
                foods=[]
                for inv in db.query(InventoryItem).filter_by(user_id=self.user_id).all():
                    item=db.get(ShopItem,inv.item_id)
                    if item and (item.category or "other")=="food" and inv.quantity>0:
                        foods.append({"id":item.id,"name":item.name,"quantity":inv.quantity,"restore":int(item.food_restore or 0)})
                hunger=state.hunger
                db.commit()
                return hunger,foods
        try:
            hunger,foods=await asyncio.to_thread(load_foods)
        except Exception:
            log.exception("Inventory feed menu failed for user %s",self.user_id)
            return await interaction.followup.send("⚠️ Food inventory could not be loaded right now. Please try again.",ephemeral=True)
        if not foods:
            return await interaction.followup.send("🍽️ You have no food in your inventory.",ephemeral=True)
        await interaction.followup.send(f"🍽️ **Feed**\nCurrent hunger: **{hunger}%**\nSelect food below.",view=FeedView(foods),ephemeral=True)
    async def battle(self,interaction):
        if interaction.user.id!=self.user_id:return await interaction.response.send_message("This inventory belongs to another player.",ephemeral=True)
        if not interaction.guild:return await interaction.response.send_message("⚔️ Start battles inside a Discord server.",ephemeral=True)
        await interaction.response.send_message("⚔️ **Battle**\nSelect a player, then set your bet.\nMinimum bet: **1,000 WC**.",view=BattleTargetView(self.user_id),ephemeral=True)

class ShopCategorySelect(discord.ui.Select):
    def __init__(self,categories,selected="all"):
        options=[discord.SelectOption(label="All Items",value="all",default=selected=="all")]
        options += [discord.SelectOption(label=c.title(),value=c,default=c==selected) for c in categories if c!="all"]
        super().__init__(placeholder="Filter global shop by category…",options=options[:25],min_values=1,max_values=1)
    async def callback(self,interaction):
        category=self.values[0]
        await interaction.response.defer()
        with SessionLocal() as db:
            all_items=db.query(ShopItem).order_by(ShopItem.price,ShopItem.id).limit(100).all()
        filtered=[x for x in all_items if category=="all" or (x.category or "other")==category]
        await interaction.edit_original_response(view=ShopBrowser(all_items,category,filtered))

class ShopBrowser(discord.ui.View):
    def __init__(self,all_items,category="all",items=None):
        super().__init__(timeout=180)
        self.all_items=all_items
        self.items=items if items is not None else all_items[:25]
        self.selected_item_id=self.items[0].id if self.items else None
        categories=sorted({(x.category or "other") for x in all_items})
        if categories:self.add_item(ShopCategorySelect(categories,category))
        options=[]
        for item in self.items[:25]:
            stock="∞" if item.stock<0 else str(item.stock)
            options.append(discord.SelectOption(label=item.name[:100],description=f"{money(item.price)} • {(item.category or 'other').title()} • Stock {stock}"[:100],value=str(item.id)))
        if options:self.add_item(ShopSelect(options))
        buy=discord.ui.Button(label="Buy Now",style=discord.ButtonStyle.success,emoji="🛒")
        cart=discord.ui.Button(label="Add to Cart",style=discord.ButtonStyle.primary,emoji="➕")
        buy_all=discord.ui.Button(label="Buy All Cart",style=discord.ButtonStyle.secondary,emoji="🧺")
        buy.callback=self.buy_now;cart.callback=self.add_cart;buy_all.callback=self.buy_all
        self.add_item(buy);self.add_item(cart);self.add_item(buy_all)
    async def buy_now(self,interaction):await purchase_shop_item(interaction,self.selected_item_id)
    async def add_cart(self,interaction):
        if not self.selected_item_id:return await interaction.response.send_message("Select an item first.",ephemeral=True)
        with SessionLocal() as db:
            item=db.get(ShopItem,self.selected_item_id)
            if not item:return await interaction.response.send_message("That item no longer exists.",ephemeral=True)
            if item.stock==0:return await interaction.response.send_message("That item is out of stock.",ephemeral=True)
            row=db.query(ShopCartItem).filter_by(user_id=interaction.user.id,item_id=item.id).first()
            if row:row.quantity+=1
            else:db.add(ShopCartItem(user_id=interaction.user.id,item_id=item.id,quantity=1))
            db.commit();quantity=row.quantity if row else 1
        await interaction.response.send_message(f"🧺 Added **{item.name}** to your cart. Quantity: **{quantity}**.",ephemeral=True)
    async def buy_all(self,interaction):await purchase_cart(interaction)

class ShopSelect(discord.ui.Select):
    def __init__(self, options):
        super().__init__(placeholder="Select a global shop item…", options=options, min_values=1, max_values=1)

    async def callback(self, interaction):
        view = self.view
        if isinstance(view, ShopBrowser):
            view.selected_item_id = int(self.values[0])
            item = next((x for x in view.items if x.id == view.selected_item_id), None)
            if item:
                await interaction.response.send_message(f"Selected **{item.name}** — **{money(item.price)}**.", ephemeral=True)


async def purchase_shop_item(interaction, item_id):
    if not item_id:
        return await interaction.response.send_message("Select an item first.", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    try:
        with SessionLocal() as db:
            item = db.query(ShopItem).filter(ShopItem.id == int(item_id)).with_for_update().first()
            account_row = db.query(EconomyAccount).filter(EconomyAccount.user_id == interaction.user.id).with_for_update().first()
            if not account_row:
                account_row = EconomyAccount(user_id=interaction.user.id, balance=0, bank=0)
                db.add(account_row)
                db.flush()
            if not item:
                return await interaction.followup.send("That global item no longer exists.", ephemeral=True)
            if item.stock == 0:
                return await interaction.followup.send("That item is out of stock.", ephemeral=True)
            final_price=item.price
            discount_row=None
            rpg_key=(item.metadata_json or {}).get("rpg_key")
            if rpg_key:
                discount_row=db.query(RPGInventory).filter_by(user_id=interaction.user.id,item_key=f"forge_discount:{rpg_key}").with_for_update().first()
                if discount_row and discount_row.quantity>0:
                    final_price=max(1,int(item.price*0.75))
            if account_row.balance < final_price:
                return await interaction.followup.send(f"You need **{money(final_price - account_row.balance)}** more WC.", ephemeral=True)
            account_row.balance -= final_price
            inv = db.query(InventoryItem).filter_by(user_id=interaction.user.id, item_id=item.id).with_for_update().first()
            if inv:
                inv.quantity += 1
            else:
                db.add(InventoryItem(user_id=interaction.user.id, item_id=item.id, quantity=1))
            if item.stock > 0:
                item.stock -= 1
            if discount_row:
                discount_row.quantity-=1
                if discount_row.quantity<=0:db.delete(discount_row)
            db.commit()
            balance_now = account_row.balance
            name = item.name
        suffix=" (25% forge discount)" if discount_row else ""
        await interaction.followup.send(f"🛍️ Purchased **{name}** for **{money(final_price)}**{suffix}. Balance: **{money(balance_now)}**.", ephemeral=True)
    except Exception:
        log.exception("Shop purchase failed")
        await interaction.followup.send("⚠️ The purchase could not be completed. Please try again.", ephemeral=True)


async def purchase_cart(interaction):
    await interaction.response.defer(ephemeral=True)
    try:
        with SessionLocal() as db:
            cart = db.query(ShopCartItem).filter_by(user_id=interaction.user.id).all()
            if not cart:
                return await interaction.followup.send("🧺 Your cart is empty.", ephemeral=True)

            total = 0
            purchases = []
            for row in cart:
                item = db.query(ShopItem).filter(ShopItem.id == row.item_id).with_for_update().first()
                if not item:
                    continue
                if item.stock == 0:
                    continue
                qty = row.quantity if item.stock < 0 else min(row.quantity, item.stock)
                if qty <= 0:
                    continue
                unit_price=item.price
                discount_qty=0
                rpg_key=(item.metadata_json or {}).get("rpg_key")
                if rpg_key:
                    voucher=db.query(RPGInventory).filter_by(user_id=interaction.user.id,item_key=f"forge_discount:{rpg_key}").with_for_update().first()
                    if voucher and voucher.quantity>0:
                        discount_qty=min(qty,voucher.quantity)
                        unit_price=max(1,int(item.price*0.75))
                total += unit_price*qty
                purchases.append((row,item,qty,unit_price,discount_qty))

            account_row = db.query(EconomyAccount).filter(EconomyAccount.user_id == interaction.user.id).with_for_update().first()
            if not account_row:
                account_row = EconomyAccount(user_id=interaction.user.id, balance=0, bank=0)
                db.add(account_row)
                db.flush()

            if not purchases:
                return await interaction.followup.send("None of the items in your cart are currently available.", ephemeral=True)
            if account_row.balance < total:
                return await interaction.followup.send(f"Your cart costs **{money(total)}**, but you have **{money(account_row.balance)}**.", ephemeral=True)

            for row,item,qty,unit_price,discount_qty in purchases:
                inv=db.query(InventoryItem).filter_by(user_id=interaction.user.id,item_id=item.id).with_for_update().first()
                if inv:inv.quantity+=qty
                else:db.add(InventoryItem(user_id=interaction.user.id,item_id=item.id,quantity=qty))
                account_row.balance-=unit_price*qty
                if item.stock>0:item.stock-=qty
                if discount_qty:
                    voucher=db.query(RPGInventory).filter_by(user_id=interaction.user.id,item_key=f"forge_discount:{(item.metadata_json or {}).get('rpg_key')}").with_for_update().first()
                    if voucher:
                        voucher.quantity-=discount_qty
                        if voucher.quantity<=0:db.delete(voucher)
                if qty>=row.quantity:db.delete(row)
                else:row.quantity-=qty

            db.commit()
            balance_now=account_row.balance
            names=", ".join(f"{item.name} ×{qty}" + (" (discount)" if discount_qty else "") for _,item,qty,unit_price,discount_qty in purchases)
        await interaction.followup.send(f"🧺 **Cart purchased**\n{names}\nTotal: **{money(total)}**\nBalance: **{money(balance_now)}**", ephemeral=True)
    except Exception:
        log.exception("Cart purchase failed")
        await interaction.followup.send("⚠️ Your cart could not be purchased right now.", ephemeral=True)


@bot.tree.command(name="shop",description="View the global WoodsClub shop")
async def shop(interaction):
    await interaction.response.defer()
    try:
        with SessionLocal() as db:
            items=db.query(ShopItem).order_by(ShopItem.price,ShopItem.id).limit(100).all()
        if not items:
            return await interaction.followup.send("🛒 The global shop is currently empty.")
        e=discord.Embed(title="WoodsClub Global Shop",description="Global items follow you across every server. Select an item, buy it now, or add it to your cart.",color=0xe8c98f)
        for x in items[:10]:
            stock="Unlimited" if x.stock < 0 else str(x.stock)
            e.add_field(name=f"{x.name} • {money(x.price)}",value=f"Type: **{(x.category or "other").title()}**\n{x.description or "Global item"}\nStock: **{stock}**" + (f"\nFood restores: **{x.food_restore} hunger**" if (x.category or "other")=="food" else ""),inline=False)
        await interaction.followup.send(embed=e, view=ShopBrowser(items))
    except Exception:
        log.exception("Failed to load global shop")
        await interaction.followup.send("⚠️ The global shop could not be loaded right now. Please try again in a moment.",ephemeral=True)

@bot.tree.command(name="inventory",description="View your unified global + RPG inventory")
async def inventory(interaction):
    await interaction.response.defer()
    with SessionLocal() as db:
        rows=db.query(InventoryItem).filter_by(user_id=interaction.user.id).all()
        items={x.id:x for x in db.query(ShopItem).all()}
        state=_hunger_state(db,interaction.user.id)
        load=db.get(RPGLoadout,interaction.user.id)
        rpg_rows=db.query(RPGInventory).filter_by(user_id=interaction.user.id).all()
        p=db.get(RPGProfile,interaction.user.id)
        catalog={}
        for item in items.values():
            meta=item.metadata_json or {}
            if meta.get("rpg_key"):catalog[meta["rpg_key"]]=item
        global_lines=[]
        for row in rows:
            item=items.get(row.item_id)
            if not item or row.quantity<=0:continue
            meta=item.metadata_json or {}
            ability=f" • {meta['ability']}" if meta.get("ability") else ""
            global_lines.append(f"{meta.get('emoji','🧩')} **{item.name}** ×{row.quantity} — {(item.category or 'other').title()}{ability}")
        material_lines=[]
        for row in rpg_rows:
            if row.item_type in {"equipment","forge_discount"}:continue
            loot=LOOT.get(row.item_key)
            label=loot[1] if loot else row.item_key
            emoji=loot[0] if loot else "🧩"
            material_lines.append(f"{emoji} **{label}** ×{row.quantity}")
        voucher_lines=[row.item_key.replace("forge_discount:","").replace("_"," ").title()+f" ×{row.quantity}" for row in rpg_rows if row.item_type=="forge_discount"]
        equipped=[]
        for slot in ("weapon","armor","accessory","pet"):
            key=getattr(load,slot,None) if load else None
            item=catalog.get(key) if key else None
            equipped.append(f"{slot.title()}: **{item.name if item else 'None'}**")
        hunger=state.hunger
        db.commit()
    level=p.level if p else 1
    e=discord.Embed(title="🎒 WoodsClub Unified Inventory",description="Global items + RPG materials + gear + pets in one inventory.",color=0x8B5CF6)
    e.add_field(name="⚔️ Equipped",value="\n".join(equipped),inline=False)
    e.add_field(name="📊 RPG Status",value=f"Level **{level}** • 🍽️ Hunger **{hunger}%**",inline=False)
    e.add_field(name="🛒 Purchased Items",value="\n".join(global_lines[:15]) if global_lines else "No purchased items yet. Use **/shop**.",inline=False)
    e.add_field(name="🧪 RPG Materials",value="\n".join(material_lines[:15]) if material_lines else "No RPG materials yet. Use **/hunt**.",inline=False)
    if voucher_lines:e.add_field(name="🔨 Forge Vouchers",value="\n".join(voucher_lines[:10]),inline=False)
    e.set_footer(text="WoodsClub Inventory • Gear must be purchased from /shop before /rpg equip")
    await send_interaction(interaction,embed=e,view=InventoryView(interaction.user.id))


level_group=app_commands.Group(name="level",description="Manage server levels and XP")
level_xp_group=app_commands.Group(name="xp",description="Manage server XP")
level_group.add_command(level_xp_group)
bot.tree.add_command(level_group)

set_group=app_commands.Group(name="set",description="Set WoodsClub server values")
bot.tree.add_command(set_group)


async def level_manager_check(interaction):
    if not interaction.guild or not isinstance(interaction.user,discord.Member) or not (interaction.user.guild_permissions.manage_guild or interaction.user.guild_permissions.administrator):
        await send_interaction(interaction,"🔒 You need Manage Server or Administrator permission.",ephemeral=True)
        return False
    return True


async def _run_server_progress_command(interaction,member,**kwargs):
    if not await level_manager_check(interaction): return
    result=await asyncio.to_thread(_server_progress_sync,interaction.guild.id,member.id,**kwargs)
    if result.get("error")=="disabled":
        return await send_interaction(interaction,"⚠️ Server Levels are disabled. Enable Levels & XP from the WoodsClub website first.",ephemeral=True)
    if result.get("error"):
        return await send_interaction(interaction,"⚠️ Server Levels are not configured yet. Enable them from the WoodsClub website first.",ephemeral=True)
    if result.get("new_level",0)>result.get("old_level",0):
        await _announce_server_level(interaction.guild,member,interaction.channel,result)
    await send_interaction(interaction,f"✅ {member.mention} is now **Level {result['new_level']}** with **{result.get('xp',0):,} XP**.",ephemeral=True)


@level_xp_group.command(name="add",description="Add server XP to a member")
@app_commands.describe(member="Member receiving XP",amount="XP to add")
@guild_only()
async def level_xp_add(interaction,member:discord.Member,amount:int):
    if amount<=0 or amount>1_000_000_000:
        return await send_interaction(interaction,"XP amount must be between 1 and 1,000,000,000.",ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    await _run_server_progress_command(interaction,member,xp_delta=amount)


@level_xp_group.command(name="set",description="Set a member's server XP")
@app_commands.describe(member="Member whose XP is changed",amount="New server XP")
@guild_only()
async def level_xp_set(interaction,member:discord.Member,amount:int):
    if amount<0 or amount>1_000_000_000:
        return await send_interaction(interaction,"XP must be between 0 and 1,000,000,000.",ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    await _run_server_progress_command(interaction,member,set_xp=amount)


@set_group.command(name="level",description="Set a member's server level")
@app_commands.describe(member="Member whose level is changed",level="New server level")
@guild_only()
async def set_level(interaction,member:discord.Member,level:int):
    if level<1 or level>10000:
        return await send_interaction(interaction,"Level must be between 1 and 10,000.",ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    await _run_server_progress_command(interaction,member,set_level=level)


@bot.tree.command(name="rank",description="View your luxury server + global rank card")
@guild_only()
async def rank(interaction):
    await interaction.response.defer()
    card = await _make_profile_card(interaction)
    if card is None:
        return await interaction.followup.send("You haven't earned XP here yet.")
    await interaction.followup.send(file=discord.File(card, filename="woodsclub-rank.png"))

@bot.tree.command(name="leaderboard",description="View a selected WoodsClub leaderboard")
@app_commands.describe(category="Choose which leaderboard to display")
@app_commands.choices(category=[
    app_commands.Choice(name="Level leaderboard", value="level"),
    app_commands.Choice(name="Global level leaderboard", value="global_level"),
    app_commands.Choice(name="RPG leaderboard", value="rpg"),
    app_commands.Choice(name="Global RPG leaderboard", value="global_rpg"),
    app_commands.Choice(name="Richest players leaderboard", value="richest"),
    app_commands.Choice(name="Global richest players leaderboard", value="global_richest"),
])
@guild_only()
async def leaderboard(interaction, category: app_commands.Choice[str]):
    await interaction.response.defer()
    guild_member_ids = [member.id for member in interaction.guild.members] if interaction.guild else []
    with SessionLocal() as db:
        if category.value == "level":
            rows = (db.query(LevelProfile)
                .filter_by(guild_id=interaction.guild.id)
                .order_by(LevelProfile.level.desc(), LevelProfile.xp.desc(), LevelProfile.user_id.asc())
                .limit(10).all())
            title = "🌲 Server Level Leaderboard"
            lines = [f"**{i}.** <@{p.user_id}> — Level **{p.level}** • {p.xp:,} XP" for i,p in enumerate(rows,1)]
        elif category.value == "global_level":
            rows = db.query(PlayerProgress).order_by(PlayerProgress.level.desc(), PlayerProgress.xp.desc(), PlayerProgress.user_id.asc()).limit(10).all()
            title = "🌍 Global Level Leaderboard"
            lines = [f"**{i}.** <@{p.user_id}> — Level **{p.level}** • {p.xp:,} XP" for i,p in enumerate(rows,1)]
        elif category.value in ("rpg", "global_rpg"):
            query = db.query(RPGProfile)
            if category.value == "rpg":
                query = query.filter(RPGProfile.user_id.in_(guild_member_ids)) if guild_member_ids else query.filter(RPGProfile.user_id == interaction.user.id)
            rows = query.order_by(RPGProfile.level.desc(), RPGProfile.xp.desc(), RPGProfile.wins.desc(), RPGProfile.user_id.asc()).limit(10).all()
            title = "⚔️ " + ("Server RPG Leaderboard" if category.value == "rpg" else "Global RPG Leaderboard")
            lines = [f"**{i}.** <@{p.user_id}> — RPG Lv **{p.level}** • {p.xp:,} XP • {p.wins} wins" for i,p in enumerate(rows,1)]
        else:
            query = db.query(EconomyAccount)
            if category.value == "richest":
                query = query.filter(EconomyAccount.user_id.in_(guild_member_ids)) if guild_member_ids else query.filter(EconomyAccount.user_id == interaction.user.id)
            rows = query.order_by((EconomyAccount.balance + EconomyAccount.bank).desc(), EconomyAccount.user_id.asc()).limit(10).all()
            title = "💰 " + ("Server Richest Players" if category.value == "richest" else "Global Richest Players")
            lines = [f"**{i}.** <@{p.user_id}> — **{money((p.balance or 0) + (p.bank or 0))}**" for i,p in enumerate(rows,1)]
    embed = discord.Embed(title=title, description="\n".join(lines) if lines else "No leaderboard data yet.", color=0xE8C98F)
    embed.set_footer(text="WoodsClub Leaderboards • Made by Himanshu")
    await send_interaction(interaction, embed=embed)

async def mod_check(interaction):
    if not interaction.guild or not isinstance(interaction.user,discord.Member) or not interaction.user.guild_permissions.moderate_members:
        await send_interaction(interaction,"You need the required Discord moderation permission.",ephemeral=True)
        return False
    return True

@bot.tree.command(name="warn",description="Warn a member")
@app_commands.describe(member="Member",reason="Reason")
@guild_only()
async def warn(interaction,member:discord.Member,reason:str="No reason provided"):
    await interaction.response.defer()
    if not await mod_check(interaction):return
    with SessionLocal() as db:db.add(Warning(guild_id=interaction.guild.id,user_id=member.id,moderator_id=interaction.user.id,reason=reason));db.commit()
    await send_interaction(interaction,f"⚠️ {member.mention} warned. **{reason}**")

@bot.tree.command(name="warnings",description="View member warnings")
@app_commands.describe(member="Member")
@guild_only()
async def warnings(interaction,member:discord.Member):
    await interaction.response.defer()
    if not await mod_check(interaction):return
    with SessionLocal() as db: rows=db.query(Warning).filter_by(guild_id=interaction.guild.id,user_id=member.id).order_by(Warning.created_at.desc()).limit(10).all()
    await send_interaction(interaction,"\n".join(f"• {x.reason}" for x in rows) if rows else "No warnings.",ephemeral=True)

@bot.tree.command(name="timeout",description="Timeout a member")
@app_commands.describe(member="Member",minutes="Duration")
@guild_only()
async def timeout(interaction,member:discord.Member,minutes:int):
    await interaction.response.defer()
    if not await mod_check(interaction):return
    if minutes<1 or minutes>40320:return await send_interaction(interaction,"Duration must be between 1 minute and 28 days.",ephemeral=True)
    await member.timeout(timedelta(minutes=minutes),reason=f"WoodsClub by {interaction.user}"); await send_interaction(interaction,f"⏱️ {member.mention} timed out for {minutes} minutes.")

@bot.tree.command(name="untimeout",description="Remove a timeout")
@guild_only()
async def untimeout(interaction,member:discord.Member):
    await interaction.response.defer()
    if not await mod_check(interaction):return
    await member.timeout(None,reason=f"WoodsClub by {interaction.user}"); await send_interaction(interaction,f"✅ Timeout removed for {member.mention}.")

@bot.tree.command(name="kick",description="Kick a member")
@guild_only()
async def kick(interaction,member:discord.Member,reason:str="No reason provided"):
    await interaction.response.defer()
    if not await mod_check(interaction):return
    await member.kick(reason=reason); await send_interaction(interaction,f"👢 Kicked **{member}**.")

@bot.tree.command(name="ban",description="Ban a member")
@guild_only()
async def ban(interaction,member:discord.Member,reason:str="No reason provided"):
    await interaction.response.defer()
    if not await mod_check(interaction):return
    await member.ban(reason=reason,delete_message_days=0); await send_interaction(interaction,f"🔨 Banned **{member}**.")

@bot.tree.command(name="unban",description="Unban a user by ID")
@guild_only()
async def unban(interaction,user_id:str):
    await interaction.response.defer()
    if not await mod_check(interaction):return
    try: uid=int(user_id); await interaction.guild.unban(discord.Object(uid),reason=f"WoodsClub by {interaction.user}")
    except (ValueError,discord.HTTPException): return await send_interaction(interaction,"Unable to unban that user.",ephemeral=True)
    await send_interaction(interaction,f"✅ Unbanned `{uid}`.")

@bot.tree.command(name="purge",description="Delete recent messages")
@app_commands.describe(amount="1-100")
@guild_only()
async def purge(interaction,amount:int):
    if not await mod_check(interaction):return
    if amount<1 or amount>100:return await send_interaction(interaction,"Amount must be 1-100.",ephemeral=True)
    if not isinstance(interaction.channel,discord.TextChannel):return await send_interaction(interaction,"This command needs a text channel.",ephemeral=True)
    await interaction.response.defer(ephemeral=True); deleted=await interaction.channel.purge(limit=amount); await interaction.followup.send(f"🧹 Deleted {len(deleted)} messages.",ephemeral=True)

# ---------------------------------------------------------------------------
# WoodsClub Economy Administration + Minigames
# ---------------------------------------------------------------------------

money_group = app_commands.Group(name="money", description="Owner-only WoodsClub currency management")
bot.tree.add_command(money_group)

def owner_only(interaction):
    return int(interaction.user.id) == int(OWNER_ID)

async def owner_money_check(interaction):
    if not owner_only(interaction):
        await send_interaction(interaction,"🔒 This command is restricted to the WoodsClub owner.", ephemeral=True)
        return False
    return True

@money_group.command(name="add", description="Add global WC to a user (owner only)")
@app_commands.describe(user="User who receives WC", amount="Amount of WC to add")
async def money_add(interaction, user: discord.User, amount: int):
    await interaction.response.defer()
    if not await owner_money_check(interaction): return
    if amount <= 0:
        return await send_interaction(interaction,"Amount must be greater than 0.", ephemeral=True)
    with SessionLocal() as db:
        a=account(db,user.id); a.balance += amount
        db.add(AuditLog(guild_id=interaction.guild.id if interaction.guild else None, actor_id=interaction.user.id, action="money_add", details=f"recipient={user.id};amount={amount}"))
        db.commit(); new_balance=a.balance
    await send_interaction(interaction,f"💰 Added **{money(amount)}** to {user.mention}. New wallet balance: **{money(new_balance)}**")

@money_group.command(name="remove", description="Remove global WC from a user (owner only)")
@app_commands.describe(user="User whose WC is removed", amount="Amount of WC to remove")
async def money_remove(interaction, user: discord.User, amount: int):
    if not await owner_money_check(interaction): return
    await interaction.response.defer()
    if amount <= 0:
        return await interaction.followup.send("Amount must be greater than 0.", ephemeral=True)
    with SessionLocal() as db:

        a=account(db,user.id)
        if a.balance < amount:
            return await interaction.followup.send(f"{user.mention} only has **{money(a.balance)}** in their wallet.", ephemeral=True)
        a.balance -= amount
        db.add(AuditLog(guild_id=interaction.guild.id if interaction.guild else None, actor_id=interaction.user.id, action="money_remove", details=f"recipient={user.id};amount={amount}"))
        db.commit(); new_balance=a.balance
    await interaction.followup.send(f"💸 Removed **{money(amount)}** from {user.mention}. New wallet balance: **{money(new_balance)}**")

@money_group.command(name="set", description="Set a user's global WC balance (owner only)")
@app_commands.describe(user="User whose balance is changed", amount="New wallet balance")
async def money_set(interaction, user: discord.User, amount: int):
    await interaction.response.defer()
    if not await owner_money_check(interaction): return
    if amount < 0:
        return await interaction.followup.send("Amount cannot be negative.", ephemeral=True)
    with SessionLocal() as db:
        a=account(db,user.id); old=a.balance; a.balance=amount
        db.add(AuditLog(guild_id=interaction.guild.id if interaction.guild else None, actor_id=interaction.user.id, action="money_set", details=f"recipient={user.id};old={old};new={amount}"))
        db.commit()
    await interaction.followup.send(f"💰 {user.mention}'s wallet is now **{money(amount)}**.")

def cooldown_remaining(db, uid, action, seconds):
    row=db.get(EconomyCooldown,(uid,action))
    if not row: return 0
    return max(0,int(seconds-(datetime.now(timezone.utc)-row.last_used).total_seconds())+1)

def set_cooldown(db, uid, action):
    row=db.get(EconomyCooldown,(uid,action)); now=datetime.now(timezone.utc)
    if row: row.last_used=now
    else: db.add(EconomyCooldown(user_id=uid,action=action,last_used=now))

def cooldown_text(seconds):
    if seconds < 60: return f"{seconds}s"
    if seconds < 3600: return f"{seconds//60}m {seconds%60}s"
    if seconds < 86400: return f"{seconds//3600}h {(seconds%3600)//60}m"
    return f"{seconds//86400}d {(seconds%86400)//3600}h"

def valid_bet(amount):
    return 0 < amount <= 1_000_000

async def take_bet(interaction, amount, action, cooldown):
    # Database work can take longer than Discord's initial 3-second interaction
    # window on a busy/mobile PostgreSQL connection. Acknowledge first, then
    # always use followup responses.
    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True)
    if not valid_bet(amount):
        await interaction.followup.send("Bet must be between 1 and 1,000,000 WC.", ephemeral=True); return False
    with SessionLocal() as db:
        remaining=cooldown_remaining(db,interaction.user.id,action,cooldown)
        if remaining:
            await interaction.followup.send(f"⏳ Try again in {cooldown_text(remaining)}.", ephemeral=True); return False
        a=account(db,interaction.user.id)
        if a.balance < amount:
            await interaction.followup.send(f"You only have {money(a.balance)} available.", ephemeral=True); return False
        a.balance -= amount; set_cooldown(db,interaction.user.id,action); db.commit()
    return True

async def finish_bet(uid, amount):
    with SessionLocal() as db:
        a=account(db,uid); a.balance += amount; db.commit(); return a.balance

@bot.tree.command(name="coinflip",description="Bet WC on heads or tails")
@app_commands.describe(bet="WC to bet",choice="heads or tails")
async def coinflip(interaction, bet:int, choice:str):
    await interaction.response.defer()
    choice=choice.lower().strip()
    if choice not in ("heads","tails"):
        return await send_interaction(interaction,"Choice must be heads or tails.",ephemeral=True)
    if not await take_bet(interaction,bet,"coinflip",30): return
    # WoodsClub coinflip odds: 40% player win, 60% player loss.
    # Decide the wager outcome independently of the selected side so both
    # heads and tails have identical odds. secrets.randbelow avoids bias.
    won = secrets.randbelow(100) < 40
    result = choice if won else ("tails" if choice == "heads" else "heads")
    if won:
        balance_now=await finish_bet(interaction.user.id,bet*2); text=f"🎉 You won {money(bet)} profit!"
    else:
        with SessionLocal() as db: balance_now=account(db,interaction.user.id).balance
        text=f"💸 You lost {money(bet)}."
    await interaction.followup.send(f"🪙 **Coin Flip**\nYou chose **{choice.title()}**.\nResult: **{result.title()}**\n{text}\nBalance: **{money(balance_now)}**")

@bot.tree.command(name="dice",description="Roll a dice and bet WC")
@app_commands.describe(bet="WC to bet")
async def dice(interaction,bet:int):
    await interaction.response.defer()
    if not await take_bet(interaction,bet,"dice",30): return
    roll=random.randint(1,6)
    if roll>=4:
        balance_now=await finish_bet(interaction.user.id,bet*2); result=f"🎉 Roll **{roll}** — you won {money(bet)} profit!"
    else:
        with SessionLocal() as db: balance_now=account(db,interaction.user.id).balance
        result=f"💸 Roll **{roll}** — you lost {money(bet)}."
    await interaction.followup.send(f"🎲 **Dice**\n{result}\nBalance: **{money(balance_now)}**")

@bot.tree.command(name="slots",description="Spin the WC slot machine")
@app_commands.describe(bet="WC to bet")
async def slots(interaction,bet:int):
    await interaction.response.defer()
    if not await take_bet(interaction,bet,"slots",60): return
    symbols=["🍒","🍋","🔔","💎","7️⃣"]; spin=[random.choice(symbols) for _ in range(3)]
    if spin[0]==spin[1]==spin[2]: multiplier=10 if spin[0]=="7️⃣" else 5
    elif len(set(spin))==2: multiplier=2
    else: multiplier=0
    payout=bet*multiplier; balance_now=await finish_bet(interaction.user.id,payout)
    result=f"🎉 Payout: {money(payout)} ({multiplier}x)" if multiplier else f"💸 You lost {money(bet)}."
    await interaction.followup.send(f"🎰 **Slots**\n{' | '.join(spin)}\n{result}\nBalance: **{money(balance_now)}**")

@bot.tree.command(name="highlow",description="Guess whether the next card is higher or lower")
@app_commands.describe(bet="WC to bet",guess="higher or lower")
async def highlow(interaction,bet:int,guess:str):
    await interaction.response.defer()
    guess=guess.lower().strip()
    if guess not in ("higher","lower"):
        return await send_interaction(interaction,"Guess must be higher or lower.",ephemeral=True)
    if not await take_bet(interaction,bet,"highlow",30): return
    first=random.randint(1,13); second=random.randint(1,13)
    won=(second>first and guess=="higher") or (second<first and guess=="lower")
    if won:
        balance_now=await finish_bet(interaction.user.id,bet*2); result=f"🎉 You won {money(bet)} profit!"
    else:
        with SessionLocal() as db: balance_now=account(db,interaction.user.id).balance
        result=f"💸 You lost {money(bet)}."
    await interaction.followup.send(f"🃏 **High / Low**\nFirst: **{first}** → Next: **{second}**\n{result}\nBalance: **{money(balance_now)}**")

@bot.tree.command(name="blackjack",description="Play a quick one-round blackjack")
@app_commands.describe(bet="WC to bet")
async def blackjack(interaction,bet:int):
    await interaction.response.defer()
    if not await take_bet(interaction,bet,"blackjack",60): return
    def hand():
        cards=[random.randint(1,11),random.randint(1,11)]; return cards,sum(cards)
    player,ps=hand(); dealer,ds=hand()
    while ps<17: player.append(random.randint(1,11)); ps=sum(player)
    while ds<17: dealer.append(random.randint(1,11)); ds=sum(dealer)
    won=ps<=21 and (ds>21 or ps>ds); push=ps<=21 and ds<=21 and ps==ds
    if push: balance_now=await finish_bet(interaction.user.id,bet); result="🤝 Push — your bet was returned."
    elif won: balance_now=await finish_bet(interaction.user.id,bet*2); result=f"🎉 You won {money(bet)} profit!"
    else:
        with SessionLocal() as db: balance_now=account(db,interaction.user.id).balance
        result=f"💸 You lost {money(bet)}."
    await interaction.followup.send(f"🃏 **Blackjack**\nYour hand: **{player}** = **{ps}**\nDealer: **{dealer}** = **{ds}**\n{result}\nBalance: **{money(balance_now)}**")

@bot.tree.command(name="mines",description="Play a risky one-click mines round")
@app_commands.describe(bet="WC to bet")
async def mines(interaction,bet:int):
    await interaction.response.defer()
    if not await take_bet(interaction,bet,"mines",120): return
    safe=random.random()<0.45; multiplier=random.choice((1.5,1.75,2.0,2.5,3.0)) if safe else 0
    payout=int(bet*multiplier) if safe else 0; balance_now=await finish_bet(interaction.user.id,payout)
    result=f"💎 Safe! Payout {money(payout)}." if safe else f"💥 Mine hit! You lost {money(bet)}."
    await interaction.followup.send(f"💣 **Mines**\n{result}\nBalance: **{money(balance_now)}**")

@bot.tree.command(name="rob",description="Risk trying to rob another user's wallet")
@app_commands.describe(user="User to rob")
async def rob(interaction,user:discord.User):
    if user.id==interaction.user.id or user.bot:
        return await send_interaction(interaction,"Choose another human user.",ephemeral=True)
    await interaction.response.defer()
    with SessionLocal() as db:

        remaining=cooldown_remaining(db,interaction.user.id,"rob",1800)
        if remaining:return await interaction.followup.send(f"⏳ Try again in {cooldown_text(remaining)}.",ephemeral=True)
        target=account(db,user.id); actor=account(db,interaction.user.id); set_cooldown(db,interaction.user.id,"rob")
        if target.balance<100:
            db.commit(); return await interaction.followup.send("🛡️ That user has too little wallet balance to rob.")
        success=random.random()<0.45
        amount=min(target.balance,random.randint(max(50,target.balance//10),max(50,target.balance//3))) if success else 0
        if success: target.balance-=amount; actor.balance+=amount
        db.commit(); balance_now=actor.balance
    if success: await interaction.followup.send(f"🥷 **Rob successful!** You stole {money(amount)} from {user.mention}.\nBalance: **{money(balance_now)}**")
    else: await interaction.followup.send(f"🚨 **Rob failed!** You escaped empty-handed.\nBalance: **{money(balance_now)}**")

@bot.tree.command(name="duel",description="Challenge another user to a WC coin duel")
@app_commands.describe(user="Opponent",bet="WC wager")
async def duel(interaction,user:discord.User,bet:int):
    await interaction.response.defer()
    if user.bot or user.id==interaction.user.id:
        return await send_interaction(interaction,"Choose another human user.",ephemeral=True)
    if not valid_bet(bet):
        return await send_interaction(interaction,"Bet must be between 1 and 1,000,000 WC.",ephemeral=True)
    with SessionLocal() as db:
        remaining=cooldown_remaining(db,interaction.user.id,"duel",60)
        if remaining:return await send_interaction(interaction,f"⏳ Try again in {cooldown_text(remaining)}.",ephemeral=True)
        a=account(db,interaction.user.id); b=account(db,user.id)
        if a.balance<bet or b.balance<bet:return await send_interaction(interaction,"Both players need enough WC for the wager.",ephemeral=True)
        a.balance-=bet; b.balance-=bet; set_cooldown(db,interaction.user.id,"duel")
        winner_id=random.choice((interaction.user.id,user.id)); winner=account(db,winner_id); winner.balance+=bet*2; db.commit(); winner_balance=winner.balance
    await send_interaction(interaction,f"⚔️ **WC Duel**\n{interaction.user.mention} vs {user.mention}\n🏆 Winner: <@{winner_id}>\nPrize: **{money(bet*2)}**\nWinner balance: **{money(winner_balance)}**")

@bot.tree.command(name="streak",description="View your daily reward streak")
async def streak(interaction):
    await interaction.response.defer()
    with SessionLocal() as db:
        s=db.get(DailyStreak,interaction.user.id)
        if not s:return await send_interaction(interaction,"🔥 You have no active daily streak yet.")
        await send_interaction(interaction,f"🔥 **Daily Streak**\nCurrent: **{s.streak} days**\nBest: **{s.best_streak} days**")



@bot.tree.command(name="globalxp",description="View your global XP")
async def globalxp(interaction):
    await interaction.response.defer(ephemeral=True)
    with SessionLocal() as db: p=db.get(PlayerProgress,interaction.user.id)
    await interaction.followup.send(f"🌲 Global XP: **{p.xp:,}** • Level **{p.level}** • Messages **{p.messages:,}**" if p else "You have not earned global XP yet.")

async def _make_profile_card(interaction):
    guild_id = interaction.guild.id if interaction.guild else None
    with SessionLocal() as db:
        global_row = db.get(PlayerProgress, interaction.user.id)
        server_row = db.get(LevelProfile, (guild_id, interaction.user.id)) if guild_id else None
        if not global_row and not server_row:
            return None
        global_xp = int(global_row.xp if global_row else 0)
        global_level = int(global_row.level if global_row else 1)
        server_xp = int(server_row.xp if server_row else 0) if guild_id else None
        server_level = int(server_row.level if server_row else 0) if guild_id else None
        global_rank = db.query(PlayerProgress).filter(PlayerProgress.xp > global_xp).count() + 1 if global_row else None
        server_rank = (db.query(LevelProfile)
            .filter(LevelProfile.guild_id == guild_id, LevelProfile.xp > server_xp)
            .count() + 1) if server_row else None
    return await asyncio.to_thread(
        build_profile_card,
        interaction.user.display_name,
        str(interaction.user.display_avatar.replace(size=256).url),
        global_xp, global_level,
        server_xp, server_level,
        interaction.guild.name if interaction.guild else None,
        global_rank, server_rank,
    )

@bot.tree.command(name="profile",description="View your luxury WoodsClub profile and rank card")
async def profile(interaction):
    await interaction.response.defer(ephemeral=True)
    card = await _make_profile_card(interaction)
    if card is None:
        return await interaction.followup.send("You haven't earned XP yet.", ephemeral=True)
    await interaction.followup.send(file=discord.File(card, filename="woodsclub-profile.png"), ephemeral=True)

@bot.tree.command(name="achievements",description="View WoodsClub achievements")
async def achievements(interaction):
    await interaction.response.defer(ephemeral=True)
    with SessionLocal() as db:
        ach=db.query(Achievement).all(); unlocked={x.achievement_id for x in db.query(UserAchievement).filter_by(user_id=interaction.user.id).all()}
    lines=[f"{'✅' if a.id in unlocked else '🔒'} **{a.name}** — {a.description}" for a in ach]
    await interaction.followup.send("🏆 **Achievements**\n"+"\n".join(lines[:25]),ephemeral=True)

@bot.tree.command(name="chest",description="Claim your daily mystery chest")
async def chest(interaction):
    await interaction.response.defer(ephemeral=True)
    with SessionLocal() as db:
        row=db.query(MysteryChestClaim).filter_by(user_id=interaction.user.id).with_for_update().first(); now=datetime.now(timezone.utc)
        if row and now-row.claimed_at<timedelta(hours=24): return await interaction.followup.send("🎁 Your mystery chest is not ready yet.",ephemeral=True)
        if row: row.claimed_at=now
        else: db.add(MysteryChestClaim(user_id=interaction.user.id,claimed_at=now))
        reward=random.randint(500,3000); account(db,interaction.user.id).balance+=reward; db.commit()
    await interaction.followup.send(f"🎁 Mystery Chest: **{money(reward)}**",ephemeral=True)

@bot.tree.command(name="invites",description="View invite statistics for you or another member")
@app_commands.describe(member="Member whose invite statistics you want to view")
@guild_only()
async def invites(interaction, member: discord.Member | None = None):
    await interaction.response.defer()
    target = member or interaction.user
    with SessionLocal() as db:
        rows=db.query(InviteRecord).filter_by(
            guild_id=interaction.guild.id,
            inviter_id=target.id,
        ).all()

    # A join is the first recorded arrival of a member; rejoin events are
    # tracked separately and never inflate the valid invite total.
    joins=sum(1 for row in rows if not row.is_rejoin)
    fake=sum(1 for row in rows if row.is_fake and not row.is_rejoin)
    rejoins=sum(1 for row in rows if row.is_rejoin)
    left=sum(1 for row in rows if row.left_at is not None)
    valid_total=max(0, joins-fake)
    still_here=sum(1 for row in rows if not row.is_rejoin and not row.is_fake and row.left_at is None)

    embed=discord.Embed(
        title="🌲 WoodsClub • Invite Statistics",
        description=(
            f"Statistics for {target.mention} in **{interaction.guild.name}**.\n"
            "Accounts younger than 30 days are counted as fake; rejoin events are shown separately."
        ),
        color=0xD4AF37,
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_thumbnail(url=target.display_avatar.url)
    if interaction.guild.icon:
        embed.set_author(name=interaction.guild.name,icon_url=interaction.guild.icon.url)
    embed.add_field(name="🏆 Valid Invites",value=f"**{valid_total}**",inline=True)
    embed.add_field(name="👥 First Joins",value=f"**{joins}**",inline=True)
    embed.add_field(name="🤖 Fake",value=f"**{fake}**",inline=True)
    embed.add_field(name="🔁 Rejoins",value=f"**{rejoins}**",inline=True)
    embed.add_field(name="🚪 Left",value=f"**{left}**",inline=True)
    embed.add_field(name="🟢 Valid Members Here",value=f"**{still_here}**",inline=True)
    embed.set_footer(text="WoodsClub Invite Tracker • Made by Himanshu")
    await send_interaction(interaction,embed=embed)


invite_group = app_commands.Group(name="invite", description="Server invite management")


@invite_group.command(name="reset", description="Reset a member's invite statistics in this server")
@app_commands.describe(user="Member whose invite statistics should be reset")
@app_commands.default_permissions(manage_guild=True)
@app_commands.checks.has_permissions(manage_guild=True)
@guild_only()
async def invite_reset(interaction, user: discord.Member):
    """Delete only this member's inviter-attributed records in the current guild."""
    await interaction.response.defer(ephemeral=True)
    with SessionLocal() as db:
        records = db.query(InviteRecord).filter_by(
            guild_id=interaction.guild.id,
            inviter_id=user.id,
        ).all()
        deleted = len(records)
        for record in records:
            db.delete(record)
        db.commit()

    await interaction.followup.send(
        f"✅ Reset **{deleted}** invite record(s) for {user.mention} in **{interaction.guild.name}**. "
        "This only affects invite statistics for this server; other servers and the member's Discord account are unchanged.",
        ephemeral=True,
    )


bot.tree.add_command(invite_group)




@bot.tree.command(name="serverinfo",description="Show information about this Discord server")
@guild_only()
async def serverinfo(interaction):
    await interaction.response.defer()
    g=interaction.guild
    e=discord.Embed(title=f"🏠 {g.name}",color=0x8b5cf6)
    e.add_field(name="Members",value=str(g.member_count or 0),inline=True)
    e.add_field(name="Channels",value=str(len(g.channels)),inline=True)
    e.add_field(name="Roles",value=str(len(g.roles)),inline=True)
    e.add_field(name="Owner",value=f"<@{g.owner_id}>" if g.owner_id else "Unknown",inline=True)
    e.add_field(name="Server ID",value=str(g.id),inline=True)
    if g.icon: e.set_thumbnail(url=g.icon.url)
    await send_interaction(interaction,embed=e)

@bot.tree.command(name="avatar",description="View a user's avatar")
@app_commands.describe(user="User")
async def avatar(interaction,user:discord.User|None=None):
    await interaction.response.defer()
    user=user or interaction.user
    e=discord.Embed(title=f"{user.display_name}'s Avatar",color=0x8b5cf6); e.set_image(url=user.display_avatar.url)
    await send_interaction(interaction,embed=e)

@bot.tree.command(name="userinfo",description="Show Discord user information")
@app_commands.describe(user="User")
async def userinfo(interaction,user:discord.Member|None=None):
    await interaction.response.defer()
    user=user or interaction.user
    e=discord.Embed(title=f"👤 {user.display_name}",color=0x8b5cf6); e.set_thumbnail(url=user.display_avatar.url)
    e.add_field(name="User ID",value=str(user.id),inline=True); e.add_field(name="Account",value=f"<t:{int(user.created_at.timestamp())}:R>",inline=True)
    if isinstance(user,discord.Member): e.add_field(name="Joined",value=f"<t:{int(user.joined_at.timestamp())}:R>" if user.joined_at else "Unknown",inline=True); e.add_field(name="Roles",value=str(max(0,len(user.roles)-1)),inline=True)
    await send_interaction(interaction,embed=e)

@bot.tree.command(name="roleinfo",description="Show information about a server role")
@app_commands.describe(role="Role")
@guild_only()
async def roleinfo(interaction,role:discord.Role):
    await interaction.response.defer()
    e=discord.Embed(title=f"🎭 {role.name}",color=role.color.value or 0x8b5cf6)
    e.add_field(name="Role ID",value=str(role.id),inline=True); e.add_field(name="Position",value=str(role.position),inline=True); e.add_field(name="Members",value=str(len(role.members)),inline=True); e.add_field(name="Mentionable",value=str(role.mentionable),inline=True)
    await send_interaction(interaction,embed=e)

@bot.tree.command(name="channelinfo",description="Show information about a text channel")
@app_commands.describe(channel="Text channel")
@guild_only()
async def channelinfo(interaction,channel:discord.TextChannel|None=None):
    await interaction.response.defer()
    channel=channel or interaction.channel
    e=discord.Embed(title=f"💬 #{channel.name}",color=0x8b5cf6); e.add_field(name="Channel ID",value=str(channel.id),inline=True); e.add_field(name="Category",value=channel.category.name if channel.category else "None",inline=True); e.add_field(name="NSFW",value=str(channel.is_nsfw()),inline=True)
    await send_interaction(interaction,embed=e)

@bot.tree.command(name="announce",description="Send an announcement to a selected channel")
@app_commands.describe(title="Announcement title",message="Announcement message",role="Optional role to ping",channel="Target text channel")
@guild_only()
async def announce(interaction,title:str,message:str,role:discord.Role|None=None,channel:discord.TextChannel|None=None):
    try:
        await interaction.response.defer()
    except discord.NotFound:
        log.warning("Announcement interaction expired before acknowledgement guild=%s user=%s", getattr(interaction.guild, "id", None), getattr(interaction.user, "id", None))
        return
    if not isinstance(interaction.user,discord.Member) or not (interaction.user.guild_permissions.manage_guild or interaction.user.guild_permissions.administrator): return await send_interaction(interaction,"You need Manage Server or Administrator permission.",ephemeral=True)
    channel=channel or interaction.channel
    if role and role.guild.id != interaction.guild.id: return await send_interaction(interaction,"The selected role must belong to this server.",ephemeral=True)
    e=discord.Embed(title=title[:256],description=message[:4096],color=0x8b5cf6,timestamp=datetime.now(timezone.utc)); e.set_footer(text="WoodsClub • Made by Himanshu")
    await channel.send(content=role.mention if role else None,embed=e,allowed_mentions=discord.AllowedMentions(roles=True))
    await send_interaction(interaction,f"📢 Announcement sent to {channel.mention}.",ephemeral=True)


@bot.tree.command(name="suggest",description="Send a community suggestion")
@app_commands.describe(content="Your suggestion")
@guild_only()
async def suggest(interaction,content:str):
    await interaction.response.defer()
    with SessionLocal() as db:
        c=db.get(ServerConfig,interaction.guild.id)
        row=Suggestion(guild_id=interaction.guild.id,user_id=interaction.user.id,content=content)
        db.add(row);db.commit(); channel_id=c.suggestion_channel if c else None
    if channel_id:
        ch=interaction.guild.get_channel(channel_id)
        if ch:
            e=discord.Embed(title="New WoodsClub Suggestion",description=content,color=0x8b5cf6);e.set_footer(text=f"Suggestion #{row.id} • {interaction.user}");await ch.send(embed=e)
    await send_interaction(interaction,f"💡 Suggestion #{row.id} submitted.",ephemeral=True)


def _poll_embed(row, ended=None):
    votes=row.votes if isinstance(row.votes,dict) else {}
    options=row.options if isinstance(row.options,list) else []
    counts=[0]*len(options)
    for value in votes.values():
        try:
            index=int(value)
            if 0 <= index < len(counts): counts[index]+=1
        except (TypeError,ValueError): pass
    total=sum(counts)
    active=bool(row.active) if ended is None else not ended
    lines=[]
    for i,option in enumerate(options):
        pct=round(counts[i]*100/total) if total else 0
        filled=round(pct/10)
        lines.append(f"**{i+1}. {option}**\n{'█'*filled}{'░'*(10-filled)}  **{counts[i]}** · {pct}%")
    end=row.ends_at
    if end and end.tzinfo is None: end=end.replace(tzinfo=timezone.utc)
    end_text=f"Ends <t:{int(end.timestamp())}:R>" if end else "No end time"
    embed=discord.Embed(title=f"📊 {row.question}"[:256],description="\n\n".join(lines),color=0x38BDF8 if active else 0x747F8D,timestamp=datetime.now(timezone.utc))
    embed.add_field(name="Poll status",value=f"{'🟢 Voting is open' if active else '🔒 Poll ended'}\n{end_text}\n🗳️ **{total}** total votes",inline=False)
    embed.set_footer(text="WoodsClub Poll • You can change your vote")
    return embed


class PollView(discord.ui.View):
    def __init__(self,poll_id:int,options:list[str],disabled:bool=False):
        super().__init__(timeout=None)
        self.poll_id=int(poll_id)
        for index,option in enumerate(options[:10]):
            button=discord.ui.Button(label=str(option)[:80],style=discord.ButtonStyle.primary,custom_id=f"woodsclub:poll:{self.poll_id}:vote:{index}",row=index//5,disabled=disabled)
            button.callback=self._vote_callback(index)
            self.add_item(button)
        close=discord.ui.Button(label="Close Poll",emoji="🔒",style=discord.ButtonStyle.secondary,custom_id=f"woodsclub:poll:{self.poll_id}:close",row=2,disabled=disabled)
        close.callback=self._close_callback()
        self.add_item(close)

    def _vote_callback(self,index):
        async def callback(interaction:discord.Interaction):
            with SessionLocal() as db:
                row=db.get(Poll,self.poll_id)
                if not row or not row.active:
                    return await interaction.response.send_message("This poll has ended.",ephemeral=True)
                end=row.ends_at
                if end and end.tzinfo is None: end=end.replace(tzinfo=timezone.utc)
                if end and datetime.now(timezone.utc)>=end:
                    row.active=False
                    db.commit()
                    return await interaction.response.send_message("This poll has ended.",ephemeral=True)
                if index>=len(row.options or []):
                    return await interaction.response.send_message("That option is unavailable.",ephemeral=True)
                votes=dict(row.votes or {})
                votes[str(interaction.user.id)]=index
                row.votes=votes
                db.commit()
                embed=_poll_embed(row)
                view=PollView(row.id,row.options,disabled=not row.active)
            await interaction.response.edit_message(embed=embed,view=view)
        return callback

    def _close_callback(self):
        async def callback(interaction:discord.Interaction):
            member=interaction.user
            if not isinstance(member,discord.Member) or not (member.guild_permissions.manage_guild or member.guild_permissions.administrator):
                return await interaction.response.send_message("You need Manage Server or Administrator permission to close this poll.",ephemeral=True)
            with SessionLocal() as db:
                row=db.get(Poll,self.poll_id)
                if not row: return await interaction.response.send_message("Poll not found.",ephemeral=True)
                row.active=False
                db.commit()
                embed=_poll_embed(row,ended=True)
                view=PollView(row.id,row.options,disabled=True)
            await interaction.response.edit_message(embed=embed,view=view)
        return callback


@tasks.loop(seconds=30)
async def poll_loop():
    now = datetime.now(timezone.utc)

    def _close_expired():
        with SessionLocal() as db:
            rows = db.query(Poll).filter(
                Poll.active == True,
                Poll.ends_at.is_not(None),
                Poll.ends_at <= now,
            ).limit(100).all()
            expired = []
            for row in rows:
                row.active = False
                expired.append((
                    row.id, row.guild_id, row.channel_id, row.message_id,
                    list(row.options or []), dict(row.votes or {}),
                    row.question, row.ends_at,
                ))
            if expired:
                db.commit()
            return expired

    try:
        expired = await asyncio.to_thread(_close_expired)
    except Exception:
        log.exception("Poll loop database operation failed; will retry next cycle")
        return

    from types import SimpleNamespace
    for poll_id, guild_id, channel_id, message_id, options, votes, question, ends_at in expired:
        guild = bot.get_guild(guild_id)
        channel = guild.get_channel(channel_id) if guild else None
        if not channel:
            continue
        try:
            message = await channel.fetch_message(message_id)
            snapshot = SimpleNamespace(
                votes=votes, options=options, active=False,
                ends_at=ends_at, question=question,
            )
            await message.edit(
                embed=_poll_embed(snapshot, ended=True),
                view=PollView(poll_id, options, disabled=True),
            )
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.warning("Could not finalize poll %s message=%s", poll_id, message_id)
        except Exception:
            log.exception("Poll finalization failed for poll %s", poll_id)

@bot.tree.command(name="poll",description="Create an interactive poll with voting buttons")
@app_commands.describe(question="Poll question",options="Options separated by | (2 to 10 options)",minutes="Voting duration in minutes (1 to 10080; default 60)")
@guild_only()
async def poll(interaction,question:str,options:str,minutes:app_commands.Range[int,1,10080]=60):
    await interaction.response.defer(ephemeral=True)
    if not isinstance(interaction.user,discord.Member) or not (interaction.user.guild_permissions.manage_guild or interaction.user.guild_permissions.administrator):
        return await send_interaction(interaction,"You need Manage Server or Administrator permission to create a poll.",ephemeral=True)
    opts=[x.strip() for x in options.split("|") if x.strip()][:10]
    if len(opts)<2: return await send_interaction(interaction,"Provide at least two options separated by `|`.",ephemeral=True)
    question=question.strip()
    if not question: return await send_interaction(interaction,"Poll question cannot be empty.",ephemeral=True)
    if any(len(x)>80 for x in opts): return await send_interaction(interaction,"Each option must be 80 characters or fewer.",ephemeral=True)
    ends_at=datetime.now(timezone.utc)+timedelta(minutes=int(minutes))
    with SessionLocal() as db:
        row=Poll(guild_id=interaction.guild.id,channel_id=interaction.channel.id,message_id=0,question=question[:256],options=opts,votes={},active=True,ends_at=ends_at)
        db.add(row);db.flush()
        message=await interaction.channel.send(embed=_poll_embed(row),view=PollView(row.id,opts))
        row.message_id=message.id
        db.commit()
        poll_id=row.id
    await send_interaction(interaction,f"📊 Poll **#{poll_id}** created. Voting ends <t:{int(ends_at.timestamp())}:R>.",ephemeral=True)

@bot.tree.command(name="giveaway",description="Create an interactive giveaway")
@app_commands.describe(
    prize="Prize for the giveaway",
    minutes="Duration in minutes",
    winners="Number of winners",
    role="Optional role required to join",
    message="Optional message shown in the giveaway embed",
)
@guild_only()
async def giveaway(
    interaction,
    prize: str,
    minutes: int,
    winners: int = 1,
    role: discord.Role | None = None,
    message: str | None = None,
):
    await interaction.response.defer()
    if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
        return await send_interaction(
            interaction,
            "You need Manage Server permission to create a giveaway.",
            ephemeral=True,
        )

    prize = prize.strip()
    custom_message = (message or "").strip()
    if not prize:
        return await send_interaction(interaction, "Prize cannot be empty.", ephemeral=True)
    if minutes < 1 or minutes > 10080:
        return await send_interaction(
            interaction,
            "Duration must be between 1 minute and 7 days.",
            ephemeral=True,
        )
    if winners < 1 or winners > 50:
        return await send_interaction(
            interaction,
            "Winners must be between 1 and 50.",
            ephemeral=True,
        )
    if len(prize) > 200:
        return await send_interaction(interaction, "Prize must be 200 characters or fewer.", ephemeral=True)
    if len(custom_message) > 1000:
        return await send_interaction(interaction, "Message must be 1000 characters or fewer.", ephemeral=True)

    end = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    embed = _giveaway_embed(
        prize,
        winners,
        end,
        custom_message=custom_message,
        required_role=role,
        joined_count=0,
    )

    msg = await interaction.channel.send(embed=embed)

    with SessionLocal() as db:
        row = Giveaway(
            guild_id=interaction.guild.id,
            channel_id=interaction.channel.id,
            message_id=msg.id,
            prize=prize[:200],
            winners=winners,
            ends_at=end,
            status="running",
            required_role_id=role.id if role else None,
            custom_message=custom_message[:1000] if custom_message else None,
        )
        db.add(row)
        db.commit()
        giveaway_id = row.id

    await msg.edit(view=GiveawayView(giveaway_id))
    await interaction.followup.send(
        "🎁 Giveaway created successfully. The winner will be announced automatically when it ends.",
        ephemeral=True,
    )


@bot.tree.command(name="giveaway-reroll", description="Reroll the winner(s) of an ended giveaway")
@app_commands.describe(giveaway_id="ID of the ended giveaway")
@guild_only()
async def giveaway_reroll(interaction, giveaway_id: int):
    await interaction.response.defer(ephemeral=True)

    if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
        return await send_interaction(interaction, "You need Manage Server permission to reroll a giveaway.", ephemeral=True)

    with SessionLocal() as db:
        giveaway = db.get(Giveaway, int(giveaway_id))
        if not giveaway or giveaway.guild_id != interaction.guild.id:
            return await send_interaction(interaction, "Giveaway not found in this server.", ephemeral=True)
        if giveaway.status != "ended":
            return await send_interaction(interaction, "Only an ended giveaway can be rerolled.", ephemeral=True)

        entries = db.query(GiveawayEntry).filter_by(giveaway_id=giveaway.id).all()
        all_ids = [int(entry.user_id) for entry in entries]
        previous_winners = {int(uid) for uid in (giveaway.winner_ids or [])}
        candidate_ids = [uid for uid in all_ids if uid not in previous_winners]

        role_id = getattr(giveaway, "required_role_id", None)
        if role_id:
            role = interaction.guild.get_role(int(role_id))
            if role:
                candidate_ids = [
                    uid for uid in candidate_ids
                    if (member := interaction.guild.get_member(uid)) is not None and role in member.roles
                ]
            else:
                candidate_ids = []

        if not candidate_ids:
            return await send_interaction(interaction, "There are no eligible participants available for a reroll.", ephemeral=True)

        selected = random.sample(candidate_ids, min(int(giveaway.winners), len(candidate_ids)))
        giveaway.winner_ids = selected
        joined_count = len(all_ids)
        db.commit()

        channel_id = int(giveaway.channel_id)
        message_id = int(giveaway.message_id)
        prize = giveaway.prize
        winner_count = int(giveaway.winners)
        end = giveaway.ends_at
        custom_message = giveaway.custom_message
        role = interaction.guild.get_role(int(role_id)) if role_id else None

    try:
        channel = interaction.guild.get_channel(channel_id)
        if not channel:
            return await send_interaction(interaction, "The giveaway channel could not be found.", ephemeral=True)

        message = await channel.fetch_message(message_id)
        await message.edit(
            embed=_giveaway_embed(
                prize,
                winner_count,
                end,
                custom_message=custom_message,
                required_role=role,
                ended=True,
                selected=selected,
                joined_count=joined_count,
            ),
            view=None,
        )
        mentions = " ".join(f"<@{uid}>" for uid in selected)
        await channel.send(
            f"🎊 **Giveaway reroll!** Congratulations {mentions}! You won **{prize}**! 🎊",
            allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
        )
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        log.exception("Could not publish giveaway reroll for giveaway %s", giveaway_id)
        return await send_interaction(interaction, "The reroll was selected, but WoodsClub could not update the giveaway message.", ephemeral=True)

    await send_interaction(interaction, f"🎉 Giveaway **#{giveaway_id}** rerolled successfully.", ephemeral=True)


DEFAULT_TICKET_FOOTER = "WoodsClub • Made by Himanshu • discord.gg/mXhtdxzkJ8"
TICKET_PREMIUM_URL = WEB_URL + "/premium"


def _ticket_is_premium(user_id):
    try:
        with SessionLocal() as db:
            row = db.get(PremiumUser, int(user_id))
            if not row or not row.expires_at:
                return False
            expires_at = row.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            else:
                expires_at = expires_at.astimezone(timezone.utc)
            return expires_at > datetime.now(timezone.utc)
    except Exception:
        log.exception("Ticket Premium lookup failed for user %s", user_id)
        return False


def _ticket_runtime(config):
    """Return the effective ticket configuration.

    Premium configuration is retained in the database after expiry, but only
    free capabilities are used until the same manager becomes Premium again.
    This makes renewal automatic without requiring the user to reconfigure.
    """
    data = (config.custom_data or {}).get("tickets", {}) if config else {}
    manager_id = data.get("manager_id") or data.get("footer_owner") or data.get("ai_owner")
    premium = bool(manager_id and _ticket_is_premium(int(manager_id)))

    definitions = data.get("definitions", [])
    if not isinstance(definitions, list):
        definitions = []

    if not definitions:
        definitions = [{
            "id": "legacy",
            "name": config.ticket_title or "Support",
            "message": config.ticket_description or "Please describe your issue.",
            "emoji": "🎫",
            "category_id": config.ticket_category,
            "panel_channel": data.get("panel_channel"),
            "call_enabled": bool(data.get("call_enabled", False)),
        }]

    active_definitions = definitions if premium else definitions[:3]
    support_roles = []
    if premium:
        raw_roles = data.get("support_roles", [])
        if isinstance(raw_roles, list):
            support_roles = [int(x) for x in raw_roles if str(x).isdigit()][:10]
        if not support_roles and getattr(config, "ticket_support_role", None):
            support_roles = [int(config.ticket_support_role)]

    footer = data.get("footer") if premium and data.get("footer") else DEFAULT_TICKET_FOOTER
    header = data.get("header") if premium and data.get("header") else (config.ticket_title or "Support Ticket")
    color = data.get("color") if premium else "#8B5CF6"
    button_text = data.get("button_text") if premium else "Open Ticket"

    try:
        color_int = int(str(color).lstrip("#"), 16)
    except (TypeError, ValueError):
        color_int = 0x8B5CF6

    return {
        "premium": premium,
        "manager_id": int(manager_id) if str(manager_id or "").isdigit() else None,
        "definitions": active_definitions,
        "all_definitions": definitions,
        "support_roles": support_roles,
        "footer": str(footer)[:2048],
        "header": str(header)[:256],
        "description": (config.ticket_description or "Select a support option below.")[:4096],
        "color": color_int,
        "button_text": str(button_text or "Open Ticket")[:80],
        "dropdown_enabled": bool(data.get("dropdown_enabled", True)),
        "ai_enabled": bool(premium and data.get("ai_enabled")),
        "claim_enabled": bool(premium and data.get("claim_enabled")),
        "transcript_channel": int(data.get("transcript_channel")) if str(data.get("transcript_channel") or "").isdigit() else (int(config.ticket_transcript_channel) if premium and config.ticket_transcript_channel else None),
    }


def _ticket_emoji(value):
    value = str(value or "🎫").strip()
    match = re.fullmatch(r"<(a?):([A-Za-z0-9_]+):(\d+)>", value)
    if match:
        try:
            return discord.PartialEmoji(name=match.group(2), id=int(match.group(3)), animated=bool(match.group(1)))
        except Exception:
            return None
    return value[:100] or "🎫"


def _ticket_select_option(definition):
    emoji = _ticket_emoji(definition.get("emoji", "🎫"))
    return discord.SelectOption(
        label=str(definition.get("name") or "Support")[:100],
        value=str(definition.get("id") or "legacy")[:100],
        description=("Open " + str(definition.get("name") or "Support"))[:100],
        emoji=emoji,
    )


def _ticket_panel_view(guild_id, page=0):
    """Build a restart-safe dynamic ticket panel view for a bot-created panel."""
    with SessionLocal() as db:
        config = db.get(ServerConfig, int(guild_id))
        if not config or not config.ticket_enabled:
            return None
        runtime = _ticket_runtime(config)

    definitions = runtime["definitions"]
    if not definitions:
        return None

    page_size = 25
    page = max(0, min(int(page), max(0, (len(definitions) - 1) // page_size)))
    start_index = page * page_size
    page_defs = definitions[start_index:start_index + page_size]

    view = discord.ui.View(timeout=None)
    if runtime["dropdown_enabled"]:
        view.add_item(TicketSelectDynamic(int(guild_id), page, [_ticket_select_option(d) for d in page_defs]))
    else:
        view.add_item(discord.ui.Button(
            label=runtime["button_text"],
            emoji="🎫",
            style=discord.ButtonStyle.primary,
            custom_id="woodsclub:ticket:open",
        ))

    if len(definitions) > page_size:
        view.add_item(TicketPageDynamic(int(guild_id), page, "prev", disabled=page <= 0))
        view.add_item(TicketPageDynamic(int(guild_id), page, "next", disabled=(page + 1) * page_size >= len(definitions)))
    return view


def _ticket_panel_embed(config):
    runtime = _ticket_runtime(config)
    return discord.Embed(
        title=runtime["header"],
        description=runtime["description"],
        color=runtime["color"],
    ).set_footer(text=runtime["footer"])


async def _create_ticket_from_type(interaction, type_id):
    if not interaction.guild:
        return await interaction.followup.send("Tickets are only available inside a server.", ephemeral=True)

    guild = interaction.guild
    user = interaction.user

    with SessionLocal() as db:
        config = db.get(ServerConfig, guild.id)
        if not config or not config.ticket_enabled:
            return await interaction.followup.send("Tickets are currently disabled for this server.", ephemeral=True)

        runtime = _ticket_runtime(config)
        selected = next((d for d in runtime["definitions"] if str(d.get("id")) == str(type_id)), None)

        if selected is None:
            all_defs = runtime["all_definitions"]
            if any(str(d.get("id")) == str(type_id) for d in all_defs) and not runtime["premium"]:
                return await interaction.followup.send(
                    "🔒 This ticket type is a Premium feature. Purchase Premium to activate it again.",
                    ephemeral=True,
                )
            return await interaction.followup.send("That ticket type is no longer available. Please use the latest ticket panel.", ephemeral=True)

        existing = db.query(Ticket).filter_by(
            guild_id=guild.id,
            user_id=user.id,
            status="open",
        ).first()
        if existing:
            channel = guild.get_channel(existing.channel_id)
            return await interaction.followup.send(
                f"You already have an open ticket: {channel.mention if channel else f'ticket #{existing.id}'}",
                ephemeral=True,
            )

        category_id = selected.get("category_id") or config.ticket_category
        panel_category = guild.get_channel(int(category_id)) if str(category_id or "").isdigit() else None
        category = panel_category if isinstance(panel_category, discord.CategoryChannel) else None

        support_role_ids = runtime["support_roles"]
        support_roles = [guild.get_role(rid) for rid in support_role_ids]
        support_roles = [role for role in support_roles if role is not None]

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
        }
        me = guild.me
        if me:
            overwrites[me] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                manage_messages=True,
            )
        for role in support_roles:
            overwrites[role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            )

        safe_type = re.sub(r"[^a-z0-9-]+", "-", str(selected.get("name") or "support").lower()).strip("-")[:18] or "support"
        safe_user = re.sub(r"[^a-z0-9-]+", "-", user.display_name.lower()).strip("-")[:18] or "user"
        channel_name = f"ticket-{safe_type}-{safe_user}"[:100]
        call_enabled = bool(selected.get("call_enabled"))

    try:
        channel = await guild.create_text_channel(
            name=channel_name,
            category=category,
            overwrites=overwrites,
            topic=f"WoodsClub ticket | owner:{user.id} | type:{str(selected.get('id'))[:80]}",
            reason=f"WoodsClub ticket opened by {user}",
        )
    except discord.Forbidden:
        return await interaction.followup.send(
            "❌ I cannot create the ticket channel. Give WoodsClub **Manage Channels** and ensure the selected category is accessible to the bot.",
            ephemeral=True,
        )
    except discord.HTTPException as exc:
        log.exception("Ticket channel creation failed")
        return await interaction.followup.send(f"❌ Discord could not create the ticket channel: {exc}", ephemeral=True)

    try:
        with SessionLocal() as db:
            ticket = Ticket(
                guild_id=guild.id,
                channel_id=channel.id,
                user_id=user.id,
                ticket_type_id=str(selected.get("id"))[:100],
                status="open",
                call_enabled=call_enabled,
            )
            db.add(ticket)
            db.commit()
            ticket_id = ticket.id

        embed = discord.Embed(
            title=str(selected.get("name") or runtime["header"])[:256],
            description=str(selected.get("message") or "Please describe your issue.")[:4096],
            color=runtime["color"],
        )
        embed.add_field(name="Ticket", value=f"#{ticket_id}", inline=True)
        embed.add_field(name="Opened by", value=user.mention, inline=True)
        embed.set_footer(text=runtime["footer"])

        controls = TicketControls(
            claim_enabled=runtime["claim_enabled"],
            call_available=False,
        )
        sent_message = await channel.send(
            content=user.mention,
            embed=embed,
            view=controls,
            allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
        )

        with SessionLocal() as db:
            fresh = db.get(Ticket, ticket_id)
            if fresh:
                fresh.ticket_message_id = sent_message.id
                db.commit()

        await interaction.followup.send(f"🎫 **{selected.get('name', 'Ticket')}** created: {channel.mention}", ephemeral=True)
    except Exception:
        log.exception("Ticket finalization failed; cleaning up channel %s", getattr(channel, "id", None))
        try:
            await channel.delete(reason="WoodsClub ticket setup failed")
        except discord.HTTPException:
            pass
        return await interaction.followup.send("❌ The ticket could not be finalized. No broken ticket was left behind.", ephemeral=True)


class TicketSelectDynamic(discord.ui.DynamicItem[discord.ui.Select], template=r"woodsclub:ticket:select:(?P<guild>\d+):(?P<page>\d+)"):
    def __init__(self, guild_id, page, options=None):
        self.guild_id = int(guild_id)
        self.page = int(page)
        select = discord.ui.Select(
            custom_id=f"woodsclub:ticket:select:{self.guild_id}:{self.page}",
            placeholder="Select the ticket you want to open",
            min_values=1,
            max_values=1,
            options=options or [],
        )
        super().__init__(select)

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match.group("guild")), int(match.group("page")))

    async def callback(self, interaction):
        if not interaction.guild or interaction.guild.id != self.guild_id:
            return
        await interaction.response.defer(ephemeral=True)
        values = (interaction.data or {}).get("values") or []
        if not values:
            return await interaction.followup.send("Please select a ticket type.", ephemeral=True)
        await _create_ticket_from_type(interaction, values[0])


class TicketPageDynamic(discord.ui.DynamicItem[discord.ui.Button], template=r"woodsclub:ticket:page:(?P<guild>\d+):(?P<page>\d+):(?P<direction>prev|next)"):
    def __init__(self, guild_id, page, direction, disabled=False):
        self.guild_id = int(guild_id)
        self.page = int(page)
        self.direction = direction
        label = "Previous" if direction == "prev" else "Next"
        button = discord.ui.Button(
            label=label,
            style=discord.ButtonStyle.secondary,
            custom_id=f"woodsclub:ticket:page:{self.guild_id}:{self.page}:{direction}",
            disabled=disabled,
        )
        super().__init__(button)

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match.group("guild")), int(match.group("page")), match.group("direction"))

    async def callback(self, interaction):
        if not interaction.guild or interaction.guild.id != self.guild_id:
            return
        await interaction.response.defer()
        new_page = self.page + (1 if self.direction == "next" else -1)
        view = _ticket_panel_view(self.guild_id, new_page)
        if not view:
            return await interaction.followup.send("Ticket panel configuration is no longer available.", ephemeral=True)
        try:
            if interaction.message:
                await interaction.message.edit(view=view)
            else:
                await interaction.edit_original_response(view=view)
        except discord.HTTPException:
            await interaction.followup.send("The ticket panel could not be updated. Please use the latest panel.", ephemeral=True)


class TicketPanel(discord.ui.View):
    """Legacy Open Ticket button view kept for old panels.

    New panels use the dropdown. Old panels remain functional and open the
    first configured ticket type or show a dropdown when multiple types exist.
    """
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Open Ticket", emoji="🎫", style=discord.ButtonStyle.primary, custom_id="woodsclub:ticket:open")
    async def open_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild:
            return await interaction.response.send_message("Tickets are only available inside a server.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        with SessionLocal() as db:
            config = db.get(ServerConfig, interaction.guild.id)
            if not config or not config.ticket_enabled:
                return await interaction.followup.send("Tickets are currently disabled for this server.", ephemeral=True)
            runtime = _ticket_runtime(config)
        if not runtime["definitions"]:
            return await interaction.followup.send("No ticket types are configured.", ephemeral=True)
        if len(runtime["definitions"]) == 1:
            return await _create_ticket_from_type(interaction, runtime["definitions"][0].get("id"))
        view = _ticket_panel_view(interaction.guild.id, 0)
        await interaction.followup.send("Select the ticket type you want to open:", view=view, ephemeral=True)


def _get_open_ticket(db, interaction):
    """Find an open ticket by guild+channel.

    If an older deployment created a channel but failed before saving the row,
    recover only when the channel's permission overwrite/topic identifies the
    owner. Never guess the guild owner as the ticket owner.
    """
    if not interaction.guild or not interaction.channel:
        return None
    ticket = db.query(Ticket).filter_by(
        guild_id=interaction.guild.id,
        channel_id=interaction.channel.id,
    ).first()
    if ticket and ticket.status == "open":
        return ticket
    if ticket:
        return None
    if not interaction.channel.name.startswith("ticket-"):
        return None

    owner_id = None
    topic = getattr(interaction.channel, "topic", "") or ""
    match = re.search(r"owner:(\d+)", topic)
    if match:
        owner_id = int(match.group(1))
    if not owner_id:
        for target, overwrite in interaction.channel.overwrites.items():
            if isinstance(target, discord.Member) and target.id != getattr(bot.user, "id", None):
                if overwrite.view_channel is True:
                    owner_id = target.id
                    break
    if not owner_id:
        return None

    config = db.get(ServerConfig, interaction.guild.id)
    configured_category = getattr(config, "ticket_category", None) if config else None
    parent_id = getattr(interaction.channel, "category_id", None)
    if configured_category and parent_id != configured_category:
        return None

    recovered = Ticket(
        guild_id=interaction.guild.id,
        channel_id=interaction.channel.id,
        user_id=owner_id,
        status="open",
    )
    db.add(recovered)
    db.commit()
    log.warning("Recovered missing WoodsClub ticket DB row for channel %s in guild %s", interaction.channel.id, interaction.guild.id)
    return recovered




async def _set_ticket_visibility(channel, guild, owner_id, support_role_ids, claimer_id=None, previous_claimer_id=None):
    """Apply the complete ticket visibility state with one Discord channel update.

    The previous implementation called set_permissions once per role/member.
    That produced several REST requests per click and could trigger rate limits.
    """
    if not channel or not guild:
        return

    overwrites = dict(channel.overwrites)

    overwrites[guild.default_role] = discord.PermissionOverwrite(
        view_channel=False,
        send_messages=False,
        read_message_history=False,
    )

    owner = guild.get_member(int(owner_id)) if owner_id else None
    if owner:
        overwrites[owner] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        )

    me = guild.me
    if me:
        overwrites[me] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            manage_channels=True,
            manage_messages=True,
        )

    claimed = bool(claimer_id)
    for role_id in support_role_ids or []:
        role = guild.get_role(int(role_id))
        if not role:
            continue
        overwrites[role] = discord.PermissionOverwrite(
            view_channel=not claimed,
            send_messages=not claimed,
            read_message_history=not claimed,
        )

    if previous_claimer_id:
        for target in list(overwrites):
            if getattr(target, "id", None) == int(previous_claimer_id):
                overwrites.pop(target, None)

    if claimed:
        claimer = guild.get_member(int(claimer_id))
        if claimer:
            overwrites[claimer] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            )

    await channel.edit(
        overwrites=overwrites,
        reason="WoodsClub ticket visibility update",
    )


def _ticket_claim_sync(interaction):
    with SessionLocal() as db:
        ticket = _get_open_ticket(db, interaction)
        if not ticket:
            return {"error": "This is not an open WoodsClub ticket."}

        config = db.get(ServerConfig, interaction.guild.id)
        runtime = _ticket_runtime(config)
        if not runtime["claim_enabled"]:
            return {"error": "🔒 Ticket Claim is a Premium feature and is currently inactive."}

        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        support_ids = set(runtime["support_roles"])
        allowed = bool(
            member and (
                member.guild_permissions.manage_guild
                or member.guild_permissions.administrator
                or any(role.id in support_ids for role in member.roles)
            )
        )
        if not allowed:
            return {"error": "You need a configured support role or Manage Server permission."}
        if not runtime["premium"]:
            return {"error": "🔒 Purchase Premium to reactivate ticket claiming."}
        if ticket.claimed_by:
            return {"error": f"This ticket is already claimed by <@{ticket.claimed_by}>."}

        ticket_id = int(ticket.id)
        owner_id = int(ticket.user_id)
        support_role_ids = list(runtime["support_roles"])
        claimer_id = int(interaction.user.id)
        ticket.claimed_by = claimer_id
        db.commit()
        return {
            "ok": True,
            "ticket_id": ticket_id,
            "owner_id": owner_id,
            "support_role_ids": support_role_ids,
            "claimer_id": claimer_id,
        }


def _ticket_restore_claim_sync(ticket_id, claimer_id):
    with SessionLocal() as db:
        fresh = db.get(Ticket, int(ticket_id))
        if fresh and fresh.claimed_by == int(claimer_id):
            fresh.claimed_by = None
            db.commit()


def _ticket_unclaim_sync(interaction):
    with SessionLocal() as db:
        ticket = _get_open_ticket(db, interaction)
        if not ticket:
            return {"error": "This is not an open WoodsClub ticket."}

        config = db.get(ServerConfig, interaction.guild.id)
        runtime = _ticket_runtime(config)
        if not runtime["claim_enabled"] or not runtime["premium"]:
            return {"error": "🔒 Purchase Premium to reactivate Claim / Unclaim."}

        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        if ticket.claimed_by != interaction.user.id and not (
            isinstance(member, discord.Member) and
            (member.guild_permissions.manage_guild or member.guild_permissions.administrator)
        ):
            return {"error": "Only the claimer or server staff can unclaim this ticket."}

        ticket_id = int(ticket.id)
        previous_claimer_id = int(ticket.claimed_by) if ticket.claimed_by else None
        owner_id = int(ticket.user_id)
        support_role_ids = list(runtime["support_roles"])
        ticket.claimed_by = None
        db.commit()
        return {
            "ok": True,
            "ticket_id": ticket_id,
            "previous_claimer_id": previous_claimer_id,
            "owner_id": owner_id,
            "support_role_ids": support_role_ids,
        }


def _ticket_close_sync(interaction):
    with SessionLocal() as db:
        ticket = _get_open_ticket(db, interaction)
        if not ticket:
            return {"error": "This is not an open WoodsClub ticket."}

        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        allowed = bool(
            member and (
                member.guild_permissions.manage_guild
                or member.guild_permissions.administrator
                or member.id == ticket.user_id
                or (ticket.claimed_by and member.id == ticket.claimed_by)
            )
        )
        if not allowed:
            return {"error": "Only the ticket owner, claimer, or server staff can close this ticket."}

        config = db.get(ServerConfig, interaction.guild.id)
        runtime = _ticket_runtime(config)
        transcript_channel_id = runtime["transcript_channel"] if runtime["premium"] else None
        ticket_id = int(ticket.id)
        ticket.status = "closed"
        ticket.closed_at = datetime.now(timezone.utc)
        db.commit()
        return {
            "ok": True,
            "ticket_id": ticket_id,
            "transcript_channel_id": transcript_channel_id,
        }


async def _archive_closed_ticket(channel, guild, ticket_id, transcript_channel_id, closed_by):
    """Finish closing a ticket without delaying the interaction response."""
    if transcript_channel_id:
        try:
            lines = []
            async for msg in channel.history(limit=500, oldest_first=True):
                if msg.content.strip():
                    lines.append(f"[{msg.created_at.isoformat()}] {msg.author} ({msg.author.id}): {msg.content}")
            transcript = "\n".join(lines)[:100000].encode("utf-8")
            target = guild.get_channel(int(transcript_channel_id))
            if target:
                await target.send(
                    f"📄 Transcript for ticket #{ticket_id} closed by {closed_by.mention}.",
                    file=discord.File(io.BytesIO(transcript), filename=f"ticket-{ticket_id}.txt"),
                    allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
                )
        except Exception:
            log.exception("Ticket transcript failed for ticket %s", ticket_id)

    try:
        overwrites = dict(channel.overwrites)
        overwrites[guild.default_role] = discord.PermissionOverwrite(
            view_channel=False,
            send_messages=False,
            read_message_history=False,
        )
        await channel.edit(
            name=f"closed-{channel.name.replace('ticket-', '')}"[:100],
            overwrites=overwrites,
            reason="WoodsClub ticket archived",
        )
        await asyncio.sleep(1)
        await channel.delete(reason="WoodsClub ticket closed")
    except discord.HTTPException:
        pass


class TicketControls(discord.ui.View):
    def __init__(self, claim_enabled=True, call_available=False):
        super().__init__(timeout=None)
        self.claim_enabled = bool(claim_enabled)
        self.call_available = bool(call_available)
        for child in self.children:
            if getattr(child, "custom_id", None) in {"woodsclub:ticket:claim", "woodsclub:ticket:unclaim"}:
                child.disabled = not self.claim_enabled
            if getattr(child, "custom_id", None) == "woodsclub:ticket:call":
                child.disabled = not self.call_available

    @discord.ui.button(label="Claim", emoji="🙋", style=discord.ButtonStyle.success, custom_id="woodsclub:ticket:claim", row=0)
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild:
            return
        await interaction.response.defer()
        result = await asyncio.to_thread(_ticket_claim_sync, interaction)
        if result.get("error"):
            return await interaction.followup.send(result["error"], ephemeral=True)

        try:
            await _set_ticket_visibility(
                interaction.channel,
                interaction.guild,
                result["owner_id"],
                result["support_role_ids"],
                claimer_id=result["claimer_id"],
            )
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Failed to apply claimed-ticket permissions for ticket %s", result["ticket_id"])
            await asyncio.to_thread(
                _ticket_restore_claim_sync,
                result["ticket_id"],
                result["claimer_id"],
            )
            return await interaction.followup.send(
                "❌ I could not update the ticket permissions, so the ticket was left unclaimed.",
                ephemeral=True,
            )

        await interaction.followup.send(
            f"🙋 Ticket claimed by {interaction.user.mention}. Support access is temporarily restricted to the claimer.",
            ephemeral=False,
        )

    @discord.ui.button(label="Unclaim", emoji="↩️", style=discord.ButtonStyle.secondary, custom_id="woodsclub:ticket:unclaim", row=0)
    async def unclaim(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild:
            return
        await interaction.response.defer()
        result = await asyncio.to_thread(_ticket_unclaim_sync, interaction)
        if result.get("error"):
            return await interaction.followup.send(result["error"], ephemeral=True)

        try:
            await _set_ticket_visibility(
                interaction.channel,
                interaction.guild,
                result["owner_id"],
                result["support_role_ids"],
                claimer_id=None,
                previous_claimer_id=result["previous_claimer_id"],
            )
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Failed to restore unclaimed-ticket permissions for ticket %s", result["ticket_id"])
            return await interaction.followup.send(
                "⚠️ The ticket was unclaimed, but Discord did not allow me to fully restore support-role visibility.",
                ephemeral=True,
            )

        await interaction.followup.send(
            "↩️ Ticket is unclaimed. All configured support members can see the ticket again.",
            ephemeral=False,
        )

    @discord.ui.button(label="Close", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="woodsclub:ticket:close", row=0)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild:
            return
        await interaction.response.defer()
        result = await asyncio.to_thread(_ticket_close_sync, interaction)
        if result.get("error"):
            return await interaction.followup.send(result["error"], ephemeral=True)

        await interaction.followup.send("🔒 Ticket closed. This channel will be archived shortly.")
        asyncio.create_task(
            _archive_closed_ticket(
                interaction.channel,
                interaction.guild,
                result["ticket_id"],
                result["transcript_channel_id"],
                interaction.user,
            )
        )

    @discord.ui.button(label="Call Support", emoji="📞", style=discord.ButtonStyle.primary, custom_id="woodsclub:ticket:call", row=1)
    async def call_support(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.guild:
            return
        await interaction.response.defer(ephemeral=True)
        result = await asyncio.to_thread(_ticket_call_sync, interaction)
        if result.get("error"):
            return await interaction.followup.send(result["error"], ephemeral=True)

        role_ids = result["role_ids"]
        if role_ids:
            mentions = " ".join(f"<@&{rid}>" for rid in role_ids)
            await interaction.channel.send(
                f"📞 **Support requested by {interaction.user.mention}**\n{mentions}",
                allowed_mentions=discord.AllowedMentions(roles=role_ids, users=[interaction.user.id], everyone=False),
            )
        else:
            await interaction.channel.send(
                f"📞 **Support requested by {interaction.user.mention}**\nNo support role is configured. Please ask server staff to check the ticket.",
                allowed_mentions=discord.AllowedMentions(users=[interaction.user.id], roles=False, everyone=False),
            )

        await interaction.followup.send("📞 Support has been notified.", ephemeral=True)


def _ticket_call_sync(interaction):
    with SessionLocal() as db:
        ticket = _get_open_ticket(db, interaction)
        if not ticket:
            return {"error": "This is not an open WoodsClub ticket."}
        if not ticket.call_enabled:
            return {"error": "The Call Support feature is not enabled for this ticket."}
        if ticket.claimed_by:
            return {"error": "A staff member has already claimed this ticket. Please continue here."}

        age = datetime.now(timezone.utc) - ticket.created_at
        if age < timedelta(hours=2):
            remaining = timedelta(hours=2) - age
            return {"error": f"📞 Call Support becomes available in about {max(1, int(remaining.total_seconds() // 60))} minutes."}
        if ticket.call_requested_at:
            return {"error": "📞 Support has already been notified for this ticket."}

        config = db.get(ServerConfig, interaction.guild.id)
        runtime = _ticket_runtime(config)
        role_ids = list(runtime["support_roles"]) if runtime["premium"] else []
        ticket.call_requested_at = datetime.now(timezone.utc)
        db.commit()
        return {"ok": True, "role_ids": role_ids}

@tasks.loop(minutes=1)
async def ticket_call_loop():
    now = datetime.now(timezone.utc)

    def _load_ticket_call_work():
        with SessionLocal() as db:
            rows = db.query(Ticket).filter(
                Ticket.status == "open",
                Ticket.call_enabled == True,
                Ticket.call_requested_at.is_(None),
                Ticket.created_at <= now - timedelta(hours=2),
            ).limit(100).all()
            return [(row.id, row.guild_id, row.channel_id, row.ticket_message_id) for row in rows]

    try:
        work = await asyncio.to_thread(_load_ticket_call_work)
    except Exception:
        # A transient PostgreSQL disconnect must not permanently stop this loop.
        log.exception("Ticket call scheduler database read failed; will retry next cycle")
        return

    for ticket_id, guild_id, channel_id, message_id in work:
        guild = bot.get_guild(guild_id)
        channel = guild.get_channel(channel_id) if guild else None
        if not channel:
            continue
        try:
            def _prepare_call_button():
                with SessionLocal() as db:
                    fresh = db.get(Ticket, ticket_id)
                    config = db.get(ServerConfig, guild_id) if fresh else None
                    if not fresh or fresh.status != "open" or fresh.claimed_by or not config:
                        return None
                    runtime = _ticket_runtime(config)
                    current_message_id = fresh.ticket_message_id
                    if not current_message_id:
                        return None
                    fresh.call_requested_at = None
                    db.commit()
                    return current_message_id, bool(runtime["claim_enabled"])

            prepared = await asyncio.to_thread(_prepare_call_button)
            if not prepared:
                continue

            current_message_id, claim_enabled = prepared
            message = await channel.fetch_message(current_message_id)
            await message.edit(view=TicketControls(
                claim_enabled=claim_enabled,
                call_available=True,
            ))
        except (discord.NotFound, discord.Forbidden):
            log.warning("Could not enable Call Support button for ticket %s; message/channel unavailable.", ticket_id)
        except Exception:
            log.exception("Ticket call-button scheduler failed for ticket %s", ticket_id)

@ticket_call_loop.before_loop
async def before_ticket_call_loop():
    await bot.wait_until_ready()


@bot.tree.command(name="ticket-panel", description="Post the configured WoodsClub ticket panel")
@guild_only()
async def ticket_panel(interaction):
    if not isinstance(interaction.user, discord.Member) or not (
        interaction.user.guild_permissions.manage_guild or interaction.user.guild_permissions.administrator
    ):
        return await send_interaction(interaction,"You need Manage Server or Administrator permission.", ephemeral=True)

    await interaction.response.defer(ephemeral=True)
    with SessionLocal() as db:
        config = db.get(ServerConfig, interaction.guild.id)
        if not config or not config.ticket_enabled:
            return await interaction.followup.send("Enable Tickets from the WoodsClub dashboard first.", ephemeral=True)
        embed = _ticket_panel_embed(config)
        runtime = _ticket_runtime(config)
        view = _ticket_panel_view(interaction.guild.id, 0)

    if not view:
        return await interaction.followup.send("No ticket types are configured.", ephemeral=True)
    try:
        await interaction.channel.send(
            embed=embed,
            view=view,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        await interaction.followup.send("🎫 Ticket panel posted.", ephemeral=True)
    except discord.HTTPException as exc:
        await interaction.followup.send(f"❌ Could not post the ticket panel: {exc}", ephemeral=True)


@bot.tree.command(name="remind", description="Create a personal WoodsClub reminder")
@app_commands.describe(minutes="Minutes from now", message="Reminder message")
async def remind(interaction, minutes: int, message: str):
    await interaction.response.defer()
    if minutes < 1 or minutes > 10080:
        return await send_interaction(interaction,"Minutes must be between 1 and 10080 (7 days).", ephemeral=True)
    when = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    with SessionLocal() as db:
        db.add(Reminder(user_id=interaction.user.id, channel_id=interaction.channel.id if interaction.channel else 0,
                        message=message[:1000], remind_at=when, sent=False))
        db.commit()
    await send_interaction(interaction,f"⏰ Reminder set for <t:{int(when.timestamp())}:R>.", ephemeral=True)


@bot.tree.command(name="birthday", description="Set your server birthday")
@app_commands.describe(month="Birth month (1-12)", day="Birth day (1-31)")
@guild_only()
async def birthday(interaction, month: int, day: int):
    await interaction.response.defer()
    if month < 1 or month > 12 or day < 1 or day > calendar.monthrange(2024, month)[1]:
        return await send_interaction(interaction,"Please provide a valid birthday month and day.", ephemeral=True)
    with SessionLocal() as db:
        db.merge(Birthday(guild_id=interaction.guild.id, user_id=interaction.user.id, month=month, day=day))
        db.commit()
    await send_interaction(interaction,f"🎂 Birthday saved as **{month:02d}/{day:02d}**.", ephemeral=True)


@bot.tree.command(name="event", description="Create a server event record")
@app_commands.describe(title="Event title", minutes="Minutes from now", description="Event description")
@guild_only()
async def event(interaction, title: str, minutes: int, description: str = ""):
    await interaction.response.defer()
    if not isinstance(interaction.user, discord.Member) or not (
        interaction.user.guild_permissions.manage_guild or interaction.user.guild_permissions.administrator
    ):
        return await send_interaction(interaction,"You need Manage Server or Administrator permission.", ephemeral=True)
    if minutes < 1 or minutes > 525600:
        return await send_interaction(interaction,"Minutes must be between 1 and 525600.", ephemeral=True)
    starts = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    with SessionLocal() as db:
        db.add(Event(guild_id=interaction.guild.id, title=title[:200], description=description[:2000],
                     starts_at=starts, channel_id=interaction.channel.id if interaction.channel else None))
        db.commit()
    await send_interaction(interaction,f"📅 Event **{title[:200]}** scheduled for <t:{int(starts.timestamp())}:F>.")


async def run():
    if not DISCORD_TOKEN: raise RuntimeError("DISCORD_TOKEN is not configured in .env")
    async with bot: await bot.start(DISCORD_TOKEN)

if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("\n🌳 WoodsClub Bot stopped safely.")
