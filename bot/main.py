import asyncio, logging, random
from datetime import datetime, timezone, timedelta
import discord
from discord import app_commands
from discord.ext import commands, tasks
from shared.config import DISCORD_TOKEN, LOG_LEVEL, OWNER_ID
from database.core import init_db, SessionLocal
from database.models import *

logging.basicConfig(level=getattr(logging, LOG_LEVEL.upper(), logging.INFO), format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
log=logging.getLogger("woodsclub")


def money(n): return f"{n:,} WC"

def account(db, uid):
    row=db.get(EconomyAccount,uid)
    if not row:
        row=EconomyAccount(user_id=uid,balance=0,bank=0); db.add(row); db.flush()
    return row

class WoodsBot(commands.Bot):
    def __init__(self):
        intents=discord.Intents.default(); intents.members=True; intents.message_content=True; intents.guilds=True
        super().__init__(command_prefix="!",intents=intents,help_command=None)

    async def setup_hook(self):
        init_db(); await self.tree.sync(); self.reminder_loop.start()

    async def on_ready(self):
        log.info("WoodsClub online as %s | %d guilds", self.user, len(self.guilds))
        await self.change_presence(activity=discord.Game("WoodsClub • Made by Himanshu"))

    async def on_guild_join(self,guild):
        with SessionLocal() as db:
            db.merge(Server(id=guild.id,name=guild.name,owner_id=guild.owner_id or 0,icon=guild.icon.key if guild.icon else None))
            db.merge(ServerConfig(guild_id=guild.id)); db.merge(SecurityConfig(guild_id=guild.id)); db.commit()

    async def on_member_join(self,member):
        with SessionLocal() as db:
            db.merge(ServerMember(guild_id=member.guild.id,user_id=member.id,nickname=member.display_name,joined_at=member.joined_at)); c=db.get(ServerConfig,member.guild.id); db.commit()
        if c and c.welcome_enabled and c.welcome_channel:
            ch=member.guild.get_channel(c.welcome_channel)
            if ch:
                e_data=c.welcome_embed or {}; desc=c.welcome_message.replace("{mention}",member.mention).replace("{user}",member.display_name).replace("{server}",member.guild.name)
                e=discord.Embed(title=e_data.get("title","Welcome to WoodsClub"),description=e_data.get("description") or desc,color=discord.Color.from_str(e_data.get("color","#8b5cf6")))
                if e_data.get("thumbnail"): e.set_thumbnail(url=e_data["thumbnail"])
                e.set_footer(text=e_data.get("footer","WoodsClub • Made by Himanshu")); await ch.send(embed=e)

    async def on_member_remove(self,member):
        with SessionLocal() as db: c=db.get(ServerConfig,member.guild.id)
        if c and c.leave_enabled and c.leave_channel:
            ch=member.guild.get_channel(c.leave_channel)
            if ch:
                d=c.leave_embed or {}; desc=c.leave_message.replace("{user}",member.display_name).replace("{server}",member.guild.name)
                e=discord.Embed(title=d.get("title","Member left"),description=d.get("description") or desc,color=discord.Color.from_str(d.get("color","#f43f5e"))); e.set_footer(text=d.get("footer","WoodsClub • Made by Himanshu")); await ch.send(embed=e)

    async def on_message(self,message):
        if message.author.bot:return
        if message.guild:
            with SessionLocal() as db:
                custom=db.query(CustomCommand).filter_by(guild_id=message.guild.id,trigger=(message.content[1:].split()[0].lower() if message.content.startswith("!") and len(message.content)>1 else ""),enabled=True).first() if message.content.startswith("!") else None
                if custom:
                    response=custom.response.replace("{user}",message.author.mention).replace("{server}",message.guild.name)
                    db.add(AnalyticsEvent(guild_id=message.guild.id,user_id=message.author.id,event="custom_command")); db.commit(); await message.channel.send(response)
                cfg=db.get(ServerConfig,message.guild.id); cd=(cfg.custom_data or {}) if cfg else {}
                if cd.get("xp_enabled",True):
                    p=db.get(LevelProfile,(message.guild.id,message.author.id))
                    if not p: p=LevelProfile(guild_id=message.guild.id,user_id=message.author.id); db.add(p)
                    p.xp += int(cd.get("xp_per_message",10)); p.messages += 1; p.level=max(p.level,p.xp//100); db.commit()
        await self.process_commands(message)

    @tasks.loop(seconds=30)
    async def reminder_loop(self):
        now=datetime.now(timezone.utc)
        with SessionLocal() as db: rows=db.query(Reminder).filter(Reminder.sent==False,Reminder.remind_at<=now).limit(50).all()
        for row in rows:
            user=self.get_user(row.user_id)
            if user:
                try: await user.send(f"⏰ **WoodsClub reminder**\n{row.message}")
                except discord.HTTPException: pass
            with SessionLocal() as db:
                fresh=db.get(Reminder,row.id)
                if fresh: fresh.sent=True; db.commit()

bot=WoodsBot()

def guild_only():
    return app_commands.guild_only()

@bot.tree.command(name="help",description="Show WoodsClub features")
async def help_cmd(interaction):
    e=discord.Embed(title="WoodsClub",description="Premium community infrastructure. Configure your server from the website.",color=0x8b5cf6)
    e.add_field(name="Community",value="/balance /daily /weekly /work /pay /shop /buy /inventory /rank /leaderboard",inline=False)
    e.add_field(name="Moderation",value="/warn /warnings /timeout /untimeout /kick /ban /unban /purge",inline=False)
    e.add_field(name="Management",value="Server configuration is website-first: " + ("https://woodsclub.onrender.com" if "woodsclub.onrender.com" else "your WoodsClub dashboard"),inline=False)
    await interaction.response.send_message(embed=e,ephemeral=True)

@bot.tree.command(name="ping",description="Check WoodsClub latency")
async def ping(interaction): await interaction.response.send_message(f"🏓 {round(bot.latency*1000)}ms")

@bot.tree.command(name="balance",description="View your global WoodsClub wallet")
async def balance(interaction):
    with SessionLocal() as db: a=account(db,interaction.user.id); db.commit(); await interaction.response.send_message(f"💰 **Global Wallet**\nWallet: **{money(a.balance)}**\nBank: **{money(a.bank)}**")

@bot.tree.command(name="daily",description="Claim your global daily reward")
async def daily(interaction):
    with SessionLocal() as db:
        a=account(db,interaction.user.id); now=datetime.now(timezone.utc)
        if a.last_daily and now-a.last_daily<timedelta(hours=24): return await interaction.response.send_message("⏳ Your daily reward is still cooling down.",ephemeral=True)
        reward=random.randint(250,500); a.balance+=reward; a.last_daily=now; db.commit()
    await interaction.response.send_message(f"✨ You received **{money(reward)}**. Your global balance is **{money(a.balance)}**.")

@bot.tree.command(name="weekly",description="Claim your global weekly reward")
async def weekly(interaction):
    with SessionLocal() as db:
        a=account(db,interaction.user.id); now=datetime.now(timezone.utc)
        if a.last_weekly and now-a.last_weekly<timedelta(days=7): return await interaction.response.send_message("⏳ Your weekly reward is still cooling down.",ephemeral=True)
        reward=random.randint(1500,3000); a.balance+=reward; a.last_weekly=now; db.commit()
    await interaction.response.send_message(f"🌟 You received **{money(reward)}**.")

@bot.tree.command(name="work",description="Work for global currency")
async def work(interaction):
    with SessionLocal() as db:
        a=account(db,interaction.user.id); now=datetime.now(timezone.utc)
        if a.last_work and now-a.last_work<timedelta(hours=1): return await interaction.response.send_message("⏳ You can work again in about an hour.",ephemeral=True)
        reward=random.randint(80,220); a.balance+=reward; a.last_work=now; db.commit()
    await interaction.response.send_message(f"🧰 You worked and earned **{money(reward)}**.")

@bot.tree.command(name="pay",description="Pay another user from your global wallet")
@app_commands.describe(user="Recipient",amount="Amount")
async def pay(interaction,user:discord.User,amount:int):
    if amount<=0:return await interaction.response.send_message("Amount must be positive.",ephemeral=True)
    with SessionLocal() as db:
        a=account(db,interaction.user.id); b=account(db,user.id)
        if a.balance<amount:return await interaction.response.send_message("You do not have enough global currency.",ephemeral=True)
        a.balance-=amount; b.balance+=amount; db.commit()
    await interaction.response.send_message(f"💸 {interaction.user.mention} paid {user.mention} **{money(amount)}**.")

@bot.tree.command(name="shop",description="View the global WoodsClub shop")
async def shop(interaction):
    with SessionLocal() as db: items=db.query(ShopItem).order_by(ShopItem.price).limit(15).all()
    if not items:return await interaction.response.send_message("🛒 The global shop is currently empty.")
    e=discord.Embed(title="WoodsClub Global Shop",description="The same shop follows you across every server.",color=0xe8c98f)
    for x in items:e.add_field(name=f"{x.name} • {money(x.price)}",value=x.description or "Global item",inline=False)
    await interaction.response.send_message(embed=e)

@bot.tree.command(name="buy",description="Buy a global shop item")
@app_commands.describe(item="Exact item name")
async def buy(interaction,item:str):
    with SessionLocal() as db:
        x=db.query(ShopItem).filter(ShopItem.name.ilike(item)).first(); a=account(db,interaction.user.id)
        if not x:return await interaction.response.send_message("That global item does not exist.",ephemeral=True)
        if a.balance<x.price:return await interaction.response.send_message("You cannot afford that item.",ephemeral=True)
        if x.stock==0:return await interaction.response.send_message("That item is out of stock.",ephemeral=True)
        a.balance-=x.price; inv=db.query(InventoryItem).filter_by(user_id=interaction.user.id,item_id=x.id).first()
        if inv: inv.quantity+=1
        else: db.add(InventoryItem(user_id=interaction.user.id,item_id=x.id,quantity=1))
        if x.stock>0:x.stock-=1
        db.commit()
    await interaction.response.send_message(f"🛍️ You bought **{x.name}** for **{money(x.price)}**.")

@bot.tree.command(name="inventory",description="View your global inventory")
async def inventory(interaction):
    with SessionLocal() as db:
        rows=db.query(InventoryItem).filter_by(user_id=interaction.user.id).all(); items={x.id:x for x in db.query(ShopItem).all()}
    if not rows:return await interaction.response.send_message("Your global inventory is empty.")
    await interaction.response.send_message("🎒 **Global Inventory**\n"+"\n".join(f"• {items[r.item_id].name} × {r.quantity}" for r in rows if r.item_id in items))

@bot.tree.command(name="rank",description="View your server XP rank")
@guild_only()
async def rank(interaction):
    with SessionLocal() as db:p=db.get(LevelProfile,(interaction.guild.id,interaction.user.id))
    if not p:return await interaction.response.send_message("You haven't earned XP here yet.")
    await interaction.response.send_message(f"🏆 **{interaction.user.display_name}** • Level **{p.level}** • **{p.xp} XP** • {p.messages} messages")

@bot.tree.command(name="leaderboard",description="View the server XP leaderboard")
@guild_only()
async def leaderboard(interaction):
    with SessionLocal() as db: rows=db.query(LevelProfile).filter_by(guild_id=interaction.guild.id).order_by(LevelProfile.level.desc(),LevelProfile.xp.desc()).limit(10).all()
    if not rows:return await interaction.response.send_message("No server XP data yet.")
    lines=[]
    for i,p in enumerate(rows,1): lines.append(f"**{i}.** <@{p.user_id}> — Level {p.level} • {p.xp} XP")
    await interaction.response.send_message("🏆 **Server Leaderboard**\n"+"\n".join(lines))

async def mod_check(interaction):
    if not interaction.guild or not isinstance(interaction.user,discord.Member) or not interaction.user.guild_permissions.moderate_members:
        await interaction.response.send_message("You need the required Discord moderation permission.",ephemeral=True); return False
    return True

@bot.tree.command(name="warn",description="Warn a member")
@app_commands.describe(member="Member",reason="Reason")
@guild_only()
async def warn(interaction,member:discord.Member,reason:str="No reason provided"):
    if not await mod_check(interaction):return
    with SessionLocal() as db:db.add(Warning(guild_id=interaction.guild.id,user_id=member.id,moderator_id=interaction.user.id,reason=reason));db.commit()
    await interaction.response.send_message(f"⚠️ {member.mention} warned. **{reason}**")

@bot.tree.command(name="warnings",description="View member warnings")
@app_commands.describe(member="Member")
@guild_only()
async def warnings(interaction,member:discord.Member):
    if not await mod_check(interaction):return
    with SessionLocal() as db: rows=db.query(Warning).filter_by(guild_id=interaction.guild.id,user_id=member.id).order_by(Warning.created_at.desc()).limit(10).all()
    await interaction.response.send_message("\n".join(f"• {x.reason}" for x in rows) if rows else "No warnings.",ephemeral=True)

@bot.tree.command(name="timeout",description="Timeout a member")
@app_commands.describe(member="Member",minutes="Duration")
@guild_only()
async def timeout(interaction,member:discord.Member,minutes:int):
    if not await mod_check(interaction):return
    if minutes<1 or minutes>40320:return await interaction.response.send_message("Duration must be between 1 minute and 28 days.",ephemeral=True)
    await member.timeout(timedelta(minutes=minutes),reason=f"WoodsClub by {interaction.user}"); await interaction.response.send_message(f"⏱️ {member.mention} timed out for {minutes} minutes.")

@bot.tree.command(name="untimeout",description="Remove a timeout")
@guild_only()
async def untimeout(interaction,member:discord.Member):
    if not await mod_check(interaction):return
    await member.timeout(None,reason=f"WoodsClub by {interaction.user}"); await interaction.response.send_message(f"✅ Timeout removed for {member.mention}.")

@bot.tree.command(name="kick",description="Kick a member")
@guild_only()
async def kick(interaction,member:discord.Member,reason:str="No reason provided"):
    if not await mod_check(interaction):return
    await member.kick(reason=reason); await interaction.response.send_message(f"👢 Kicked **{member}**.")

@bot.tree.command(name="ban",description="Ban a member")
@guild_only()
async def ban(interaction,member:discord.Member,reason:str="No reason provided"):
    if not await mod_check(interaction):return
    await member.ban(reason=reason,delete_message_days=0); await interaction.response.send_message(f"🔨 Banned **{member}**.")

@bot.tree.command(name="unban",description="Unban a user by ID")
@guild_only()
async def unban(interaction,user_id:str):
    if not await mod_check(interaction):return
    try: uid=int(user_id); await interaction.guild.unban(discord.Object(uid),reason=f"WoodsClub by {interaction.user}")
    except (ValueError,discord.HTTPException): return await interaction.response.send_message("Unable to unban that user.",ephemeral=True)
    await interaction.response.send_message(f"✅ Unbanned `{uid}`.")

@bot.tree.command(name="purge",description="Delete recent messages")
@app_commands.describe(amount="1-100")
@guild_only()
async def purge(interaction,amount:int):
    if not await mod_check(interaction):return
    if amount<1 or amount>100:return await interaction.response.send_message("Amount must be 1-100.",ephemeral=True)
    if not isinstance(interaction.channel,discord.TextChannel):return await interaction.response.send_message("This command needs a text channel.",ephemeral=True)
    await interaction.response.defer(ephemeral=True); deleted=await interaction.channel.purge(limit=amount); await interaction.followup.send(f"🧹 Deleted {len(deleted)} messages.",ephemeral=True)

async def run():
    if not DISCORD_TOKEN: raise RuntimeError("DISCORD_TOKEN is not configured in .env")
    async with bot: await bot.start(DISCORD_TOKEN)

if __name__=="__main__": asyncio.run(run())

@bot.tree.command(name="deposit",description="Move global wallet currency into your bank")
@app_commands.describe(amount="Amount")
async def deposit(interaction,amount:int):
    if amount<=0:return await interaction.response.send_message("Amount must be positive.",ephemeral=True)
    with SessionLocal() as db:
        a=account(db,interaction.user.id)
        if a.balance<amount:return await interaction.response.send_message("You do not have enough wallet currency.",ephemeral=True)
        a.balance-=amount;a.bank+=amount;db.commit()
    await interaction.response.send_message(f"🏦 Deposited **{money(amount)}**.")

@bot.tree.command(name="withdraw",description="Move global bank currency into your wallet")
@app_commands.describe(amount="Amount")
async def withdraw(interaction,amount:int):
    if amount<=0:return await interaction.response.send_message("Amount must be positive.",ephemeral=True)
    with SessionLocal() as db:
        a=account(db,interaction.user.id)
        if a.bank<amount:return await interaction.response.send_message("You do not have enough bank currency.",ephemeral=True)
        a.bank-=amount;a.balance+=amount;db.commit()
    await interaction.response.send_message(f"💳 Withdrew **{money(amount)}**.")

@bot.tree.command(name="suggest",description="Send a community suggestion")
@app_commands.describe(content="Your suggestion")
@guild_only()
async def suggest(interaction,content:str):
    with SessionLocal() as db:
        c=db.get(ServerConfig,interaction.guild.id)
        row=Suggestion(guild_id=interaction.guild.id,user_id=interaction.user.id,content=content)
        db.add(row);db.commit(); channel_id=c.suggestion_channel if c else None
    if channel_id:
        ch=interaction.guild.get_channel(channel_id)
        if ch:
            e=discord.Embed(title="New WoodsClub Suggestion",description=content,color=0x8b5cf6);e.set_footer(text=f"Suggestion #{row.id} • {interaction.user}");await ch.send(embed=e)
    await interaction.response.send_message(f"💡 Suggestion #{row.id} submitted.",ephemeral=True)

@bot.tree.command(name="poll",description="Create a simple community poll")
@app_commands.describe(question="Question",options="Options separated by |")
@guild_only()
async def poll(interaction,question:str,options:str):
    opts=[x.strip() for x in options.split("|") if x.strip()][:10]
    if len(opts)<2:return await interaction.response.send_message("Provide at least two options separated by `|`.",ephemeral=True)
    text="\n".join(f"{i+1}. {x}" for i,x in enumerate(opts))
    e=discord.Embed(title=question,description=text,color=0x38bdf8);e.set_footer(text="WoodsClub Poll")
    msg=await interaction.channel.send(embed=e)
    with SessionLocal() as db: db.add(Poll(guild_id=interaction.guild.id,channel_id=interaction.channel.id,message_id=msg.id,question=question,options=opts,votes={}));db.commit()
    await interaction.response.send_message("📊 Poll created.",ephemeral=True)

@bot.tree.command(name="giveaway",description="Create a giveaway record")
@app_commands.describe(prize="Prize",minutes="Duration",winners="Winner count")
@guild_only()
async def giveaway(interaction,prize:str,minutes:int,winners:int=1):
    if not isinstance(interaction.user,discord.Member) or not interaction.user.guild_permissions.manage_guild:return await interaction.response.send_message("You need Manage Server permission.",ephemeral=True)
    if minutes<1 or winners<1:return await interaction.response.send_message("Duration and winners must be positive.",ephemeral=True)
    end=datetime.now(timezone.utc)+timedelta(minutes=minutes)
    e=discord.Embed(title="🎉 WoodsClub Giveaway",description=f"**{prize}**\nReact or follow the instructions to participate.\nEnds <t:{int(end.timestamp())}:R>\nWinners: **{winners}**",color=0xe8c98f);e.set_footer(text="WoodsClub Giveaway")
    msg=await interaction.channel.send(embed=e)
    with SessionLocal() as db: db.add(Giveaway(guild_id=interaction.guild.id,channel_id=interaction.channel.id,message_id=msg.id,prize=prize,winners=winners,ends_at=end));db.commit()
    await interaction.response.send_message("🎁 Giveaway created.",ephemeral=True)
