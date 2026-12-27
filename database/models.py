from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import String, Integer, BigInteger, Boolean, DateTime, Text, ForeignKey, UniqueConstraint, JSON, Numeric
from sqlalchemy.orm import Mapped, mapped_column
from .core import Base

def now(): return datetime.now(timezone.utc)

class SiteSetting(Base):
    """Persistent website settings, including long-form theme and branding values."""
    __tablename__ = "site_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class User(Base):
    __tablename__="users"
    id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    username: Mapped[str]=mapped_column(String(120))
    # Discord login username is kept separately from the display name stored in username.
    discord_username: Mapped[str|None]=mapped_column(String(120),nullable=True)
    avatar: Mapped[str|None]=mapped_column(String(500),nullable=True)
    profile_fetched_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)

class Server(Base):
    __tablename__="servers"
    id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    name: Mapped[str]=mapped_column(String(200))
    icon: Mapped[str|None]=mapped_column(String(500),nullable=True)
    owner_id: Mapped[int]=mapped_column(BigInteger,default=0)
    joined_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)

class ServerConfig(Base):
    __tablename__="server_configs"
    guild_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    welcome_enabled: Mapped[bool]=mapped_column(Boolean,default=False)
    welcome_channel: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    welcome_message: Mapped[str]=mapped_column(Text,default="Welcome {mention} to **{server}**!")
    welcome_embed: Mapped[dict]=mapped_column(JSON,default=dict)
    leave_enabled: Mapped[bool]=mapped_column(Boolean,default=False)
    leave_channel: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    leave_message: Mapped[str]=mapped_column(Text,default="{user} has left {server}.")
    leave_embed: Mapped[dict]=mapped_column(JSON,default=dict)
    log_channel: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    ticket_category: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    ticket_support_role: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    ticket_transcript_channel: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    ticket_title: Mapped[str]=mapped_column(String(200),default="Support Ticket")
    ticket_description: Mapped[str]=mapped_column(Text,default="Press the button below to open a private ticket.")
    ticket_enabled: Mapped[bool]=mapped_column(Boolean,default=True)
    suggestion_channel: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    announcement_channel: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    public_page: Mapped[bool]=mapped_column(Boolean,default=True)
    automod_enabled: Mapped[bool]=mapped_column(Boolean,default=False)
    anti_spam: Mapped[bool]=mapped_column(Boolean,default=False)
    anti_links: Mapped[bool]=mapped_column(Boolean,default=False)
    security_level: Mapped[str]=mapped_column(String(30),default="standard")
    custom_data: Mapped[dict]=mapped_column(JSON,default=dict)

class PremiumUser(Base):
    __tablename__="premium_users"
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    expires_at: Mapped[datetime]=mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)

class AIConfig(Base):
    __tablename__="ai_configs"
    guild_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    configured_by: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    enabled: Mapped[bool]=mapped_column(Boolean,default=False)
    channel_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    personality: Mapped[str]=mapped_column(String(50),default="friendly")
    custom_instructions: Mapped[str]=mapped_column(Text,default="")
    mention_only: Mapped[bool]=mapped_column(Boolean,default=False)
    history_limit: Mapped[int]=mapped_column(Integer,default=8)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
    updated_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now,onupdate=now)

class EconomyAccount(Base):
    __tablename__="economy_accounts"
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    balance: Mapped[int]=mapped_column(Integer,default=0)
    bank: Mapped[int]=mapped_column(Integer,default=0)
    last_daily: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    last_weekly: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    last_work: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)


class BankTransaction(Base):
    __tablename__="bank_transactions"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    user_id: Mapped[int]=mapped_column(BigInteger,index=True)
    transaction_type: Mapped[str]=mapped_column(String(20))
    amount: Mapped[int]=mapped_column(Integer)
    balance_after: Mapped[int]=mapped_column(Integer)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now,index=True)


class EconomyCooldown(Base):
    __tablename__="economy_cooldowns"
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    action: Mapped[str]=mapped_column(String(50),primary_key=True)
    last_used: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)

class DailyStreak(Base):
    __tablename__="daily_streaks"
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    streak: Mapped[int]=mapped_column(Integer,default=0)
    last_claim: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    best_streak: Mapped[int]=mapped_column(Integer,default=0)

class ShopItem(Base):
    __tablename__="shop_items"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    name: Mapped[str]=mapped_column(String(100),unique=True)
    description: Mapped[str]=mapped_column(Text,default="")
    price: Mapped[int]=mapped_column(Integer)
    stock: Mapped[int]=mapped_column(Integer,default=-1)
    category: Mapped[str]=mapped_column(String(30),default="other")
    food_restore: Mapped[int]=mapped_column(Integer,default=0)
    metadata_json: Mapped[dict]=mapped_column(JSON,default=dict)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)

class HungerState(Base):
    __tablename__="hunger_states"
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    hunger: Mapped[int]=mapped_column(Integer,default=100)
    updated_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now,onupdate=now)


class Battle(Base):
    __tablename__="battles"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    challenger_id: Mapped[int]=mapped_column(BigInteger,index=True)
    opponent_id: Mapped[int]=mapped_column(BigInteger,index=True)
    bet: Mapped[int]=mapped_column(Integer)
    status: Mapped[str]=mapped_column(String(20),default="pending",index=True)
    winner_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
    expires_at: Mapped[datetime]=mapped_column(DateTime(timezone=True))


class InventoryItem(Base):
    __tablename__="inventory_items"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    user_id: Mapped[int]=mapped_column(BigInteger,index=True)
    item_id: Mapped[int]=mapped_column(ForeignKey("shop_items.id"))
    quantity: Mapped[int]=mapped_column(Integer,default=1)
    __table_args__=(UniqueConstraint("user_id","item_id",name="uq_inventory_user_item"),)


class ShopCartItem(Base):
    __tablename__="shop_cart_items"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    user_id: Mapped[int]=mapped_column(BigInteger,index=True)
    item_id: Mapped[int]=mapped_column(ForeignKey("shop_items.id"))
    quantity: Mapped[int]=mapped_column(Integer,default=1)
    __table_args__=(UniqueConstraint("user_id","item_id",name="uq_shop_cart_user_item"),)

class Warning(Base):
    __tablename__="warnings"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    guild_id: Mapped[int]=mapped_column(BigInteger,index=True)
    user_id: Mapped[int]=mapped_column(BigInteger,index=True)
    moderator_id: Mapped[int]=mapped_column(BigInteger)
    reason: Mapped[str]=mapped_column(Text)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)

class Ticket(Base):
    __tablename__="tickets"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    guild_id: Mapped[int]=mapped_column(BigInteger,index=True)
    channel_id: Mapped[int]=mapped_column(BigInteger,unique=True)
    user_id: Mapped[int]=mapped_column(BigInteger)
    ticket_type_id: Mapped[str|None]=mapped_column(String(100),nullable=True)
    ticket_message_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    claimed_by: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    status: Mapped[str]=mapped_column(String(20),default="open")
    call_enabled: Mapped[bool]=mapped_column(Boolean,default=False)
    call_requested_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
    closed_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)

class TicketMessage(Base):
    __tablename__="ticket_messages"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    ticket_id: Mapped[int]=mapped_column(ForeignKey("tickets.id"))
    author_id: Mapped[int]=mapped_column(BigInteger)
    content: Mapped[str]=mapped_column(Text)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)

class Giveaway(Base):
    __tablename__="giveaways"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    guild_id: Mapped[int]=mapped_column(BigInteger)
    channel_id: Mapped[int]=mapped_column(BigInteger)
    message_id: Mapped[int]=mapped_column(BigInteger,unique=True)
    prize: Mapped[str]=mapped_column(String(200))
    winners: Mapped[int]=mapped_column(Integer,default=1)
    ends_at: Mapped[datetime]=mapped_column(DateTime(timezone=True))
    status: Mapped[str]=mapped_column(String(20),default="running")
    required_role_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    custom_message: Mapped[str|None]=mapped_column(String(1000),nullable=True)
    winner_ids: Mapped[list]=mapped_column(JSON,default=list)

class GiveawayEntry(Base):
    __tablename__="giveaway_entries"
    giveaway_id: Mapped[int]=mapped_column(ForeignKey("giveaways.id"),primary_key=True)
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    joined_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)


class LevelProfile(Base):
    __tablename__="level_profiles"
    guild_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    xp: Mapped[int]=mapped_column(Integer,default=0)
    level: Mapped[int]=mapped_column(Integer,default=0)
    messages: Mapped[int]=mapped_column(Integer,default=0)

class CustomCommand(Base):
    __tablename__="custom_commands"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    guild_id: Mapped[int]=mapped_column(BigInteger,index=True)
    created_by: Mapped[int|None]=mapped_column(BigInteger,index=True,nullable=True)
    trigger: Mapped[str]=mapped_column(String(100))
    response: Mapped[str]=mapped_column(Text)
    enabled: Mapped[bool]=mapped_column(Boolean,default=True)
    __table_args__=(UniqueConstraint("guild_id","trigger",name="uq_custom_command"),)

class Suggestion(Base):
    __tablename__="suggestions"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    guild_id: Mapped[int]=mapped_column(BigInteger)
    user_id: Mapped[int]=mapped_column(BigInteger)
    content: Mapped[str]=mapped_column(Text)
    status: Mapped[str]=mapped_column(String(20),default="pending")
    message_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)

class Poll(Base):
    __tablename__="polls"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    guild_id: Mapped[int]=mapped_column(BigInteger)
    channel_id: Mapped[int]=mapped_column(BigInteger)
    message_id: Mapped[int]=mapped_column(BigInteger,unique=True)
    question: Mapped[str]=mapped_column(Text)
    options: Mapped[list]=mapped_column(JSON,default=list)
    votes: Mapped[dict]=mapped_column(JSON,default=dict)
    active: Mapped[bool]=mapped_column(Boolean,default=True)
    ends_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)

class Reminder(Base):
    __tablename__="reminders"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    user_id: Mapped[int]=mapped_column(BigInteger)
    channel_id: Mapped[int]=mapped_column(BigInteger)
    message: Mapped[str]=mapped_column(Text)
    remind_at: Mapped[datetime]=mapped_column(DateTime(timezone=True))
    sent: Mapped[bool]=mapped_column(Boolean,default=False)

class Event(Base):
    __tablename__="events"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    guild_id: Mapped[int]=mapped_column(BigInteger)
    title: Mapped[str]=mapped_column(String(200))
    description: Mapped[str]=mapped_column(Text,default="")
    starts_at: Mapped[datetime]=mapped_column(DateTime(timezone=True))
    channel_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True)

class Birthday(Base):
    __tablename__="birthdays"
    guild_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    month: Mapped[int]=mapped_column(Integer)
    day: Mapped[int]=mapped_column(Integer)

class RoleMenu(Base):
    __tablename__="role_menus"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    guild_id: Mapped[int]=mapped_column(BigInteger)
    channel_id: Mapped[int]=mapped_column(BigInteger)
    message_id: Mapped[int]=mapped_column(BigInteger,unique=True)
    roles: Mapped[dict]=mapped_column(JSON,default=dict)

class AnalyticsEvent(Base):
    __tablename__="analytics_events"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    guild_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True,index=True)
    user_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    event: Mapped[str]=mapped_column(String(100))
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now,index=True)

class SupportRequest(Base):
    __tablename__="support_requests"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    user_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True,index=True)
    username: Mapped[str]=mapped_column(String(120),default="Guest")
    request_type: Mapped[str]=mapped_column(String(30),default="support")
    subject: Mapped[str]=mapped_column(String(200))
    message: Mapped[str]=mapped_column(Text)
    guild_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True,index=True)
    status: Mapped[str]=mapped_column(String(30),default="open",index=True)
    staff_note: Mapped[str]=mapped_column(Text,default="")
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
    updated_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now,onupdate=now)


class AuditLog(Base):
    __tablename__="audit_logs"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    guild_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True,index=True)
    actor_id: Mapped[int]=mapped_column(BigInteger)
    action: Mapped[str]=mapped_column(String(100))
    details: Mapped[str]=mapped_column(Text,default="")
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)

class SecurityConfig(Base):
    __tablename__="security_configs"
    guild_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    verification_level: Mapped[str]=mapped_column(String(30),default="standard")
    raid_protection: Mapped[bool]=mapped_column(Boolean,default=False)
    mention_limit: Mapped[int]=mapped_column(Integer,default=5)
    invite_filter: Mapped[bool]=mapped_column(Boolean,default=False)
    word_filter: Mapped[list]=mapped_column(JSON,default=list)

class ServerMember(Base):
    __tablename__="server_members"
    guild_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    nickname: Mapped[str|None]=mapped_column(String(200),nullable=True)
    joined_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)


class InviteRecord(Base):
    __tablename__="invite_records"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    guild_id: Mapped[int]=mapped_column(BigInteger,index=True)
    member_id: Mapped[int]=mapped_column(BigInteger,index=True)
    inviter_id: Mapped[int]=mapped_column(BigInteger,index=True)
    joined_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
    left_at: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    is_rejoin: Mapped[bool]=mapped_column(Boolean,default=False)
    is_fake: Mapped[bool]=mapped_column(Boolean,default=False)


class PlayerProgress(Base):
    __tablename__="player_progress"
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    xp: Mapped[int]=mapped_column(Integer,default=0)
    level: Mapped[int]=mapped_column(Integer,default=1)
    messages: Mapped[int]=mapped_column(Integer,default=0)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
    updated_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now,onupdate=now)


class Achievement(Base):
    __tablename__="achievements"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    code: Mapped[str]=mapped_column(String(60),unique=True)
    name: Mapped[str]=mapped_column(String(120))
    description: Mapped[str]=mapped_column(Text)
    xp_reward: Mapped[int]=mapped_column(Integer,default=0)
    coin_reward: Mapped[int]=mapped_column(Integer,default=0)


class UserAchievement(Base):
    __tablename__="user_achievements"
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    achievement_id: Mapped[int]=mapped_column(ForeignKey("achievements.id"),primary_key=True)
    unlocked_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)


class MysteryChestClaim(Base):
    __tablename__="mystery_chest_claims"
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    claimed_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)



class MobileAuthCode(Base):
    __tablename__ = "mobile_auth_codes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class MobileSession(Base):
    __tablename__ = "mobile_sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class MobileDevice(Base):
    __tablename__ = "mobile_devices"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    fcm_token: Mapped[str] = mapped_column(String(500), unique=True, index=True)
    platform: Mapped[str] = mapped_column(String(20), default="android")
    app_version: Mapped[str] = mapped_column(String(40), default="1.0.0")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AppNotification(Base):
    __tablename__ = "app_notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(Text)
    audience: Mapped[str] = mapped_column(String(20), default="all", index=True)
    category: Mapped[str] = mapped_column(String(40), default="announcement", index=True)
    action_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class AppNotificationRead(Base):
    __tablename__ = "app_notification_reads"
    notification_id: Mapped[int] = mapped_column(ForeignKey("app_notifications.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class NotificationAutomationLog(Base):
    __tablename__ = "notification_automation_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    automation_key: Mapped[str] = mapped_column(String(80), index=True)
    run_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("user_id", "automation_key", "run_date", name="uq_notification_automation_day"),)


class RPGProfile(Base):
    __tablename__="rpg_profiles"
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    xp: Mapped[int]=mapped_column(Integer,default=0)
    level: Mapped[int]=mapped_column(Integer,default=1)
    energy: Mapped[int]=mapped_column(Integer,default=100)
    hunts: Mapped[int]=mapped_column(Integer,default=0)
    kills: Mapped[int]=mapped_column(Integer,default=0)
    wins: Mapped[int]=mapped_column(Integer,default=0)
    losses: Mapped[int]=mapped_column(Integer,default=0)
    win_streak: Mapped[int]=mapped_column(Integer,default=0)
    best_win_streak: Mapped[int]=mapped_column(Integer,default=0)
    hunt_earnings: Mapped[int]=mapped_column(Integer,default=0)
    boss_damage: Mapped[int]=mapped_column(Integer,default=0)
    boss_hp: Mapped[int|None]=mapped_column(Integer,nullable=True)
    last_hunt: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    last_rest: Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
    updated_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now,onupdate=now)


class RPGInventory(Base):
    __tablename__="rpg_inventory"
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    item_key: Mapped[str]=mapped_column(String(80),primary_key=True)
    quantity: Mapped[int]=mapped_column(Integer,default=1)
    item_type: Mapped[str]=mapped_column(String(30),default="material")


class RPGLoadout(Base):
    __tablename__="rpg_loadouts"
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    weapon: Mapped[str|None]=mapped_column(String(80),nullable=True)
    armor: Mapped[str|None]=mapped_column(String(80),nullable=True)
    accessory: Mapped[str|None]=mapped_column(String(80),nullable=True)
    pet: Mapped[str|None]=mapped_column(String(80),nullable=True)


class RPGBattle(Base):
    __tablename__="rpg_battles"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    guild_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True,index=True)
    challenger_id: Mapped[int]=mapped_column(BigInteger,index=True)
    opponent_id: Mapped[int]=mapped_column(BigInteger,index=True)
    turn_user_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    challenger_hp: Mapped[int]=mapped_column(Integer,default=0)
    opponent_hp: Mapped[int]=mapped_column(Integer,default=0)
    challenger_energy: Mapped[int]=mapped_column(Integer,default=100)
    opponent_energy: Mapped[int]=mapped_column(Integer,default=100)
    bet: Mapped[int]=mapped_column(Integer,default=0)
    status: Mapped[str]=mapped_column(String(20),default="pending",index=True)
    winner_id: Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
    expires_at: Mapped[datetime]=mapped_column(DateTime(timezone=True))


class RPGBoss(Base):
    __tablename__="rpg_bosses"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    day_key: Mapped[str]=mapped_column(String(20),unique=True,index=True)
    name: Mapped[str]=mapped_column(String(120))
    emoji: Mapped[str]=mapped_column(String(10),default="🐉")
    max_hp: Mapped[int]=mapped_column(Integer)
    hp: Mapped[int]=mapped_column(Integer)
    attack: Mapped[int]=mapped_column(Integer,default=700)
    defense: Mapped[int]=mapped_column(Integer,default=300)
    status: Mapped[str]=mapped_column(String(20),default="active",index=True)
    ends_at: Mapped[datetime]=mapped_column(DateTime(timezone=True))


class RPGBossContribution(Base):
    __tablename__="rpg_boss_contributions"
    boss_id: Mapped[int]=mapped_column(ForeignKey("rpg_bosses.id"),primary_key=True)
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    damage: Mapped[int]=mapped_column(Integer,default=0)


class RPGQuestState(Base):
    __tablename__="rpg_quest_states"
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    day_key: Mapped[str]=mapped_column(String(20))
    hunts: Mapped[int]=mapped_column(Integer,default=0)
    wins: Mapped[int]=mapped_column(Integer,default=0)
    kills: Mapped[int]=mapped_column(Integer,default=0)
    wc_earned: Mapped[int]=mapped_column(Integer,default=0)
    rewarded: Mapped[bool]=mapped_column(Boolean,default=False)


class RPGSpawnedBoss(Base):
    __tablename__="rpg_spawned_bosses"
    id: Mapped[int]=mapped_column(Integer,primary_key=True,autoincrement=True)
    name: Mapped[str]=mapped_column(String(120))
    max_hp: Mapped[Decimal]=mapped_column(Numeric(30,0))
    hp: Mapped[Decimal]=mapped_column(Numeric(30,0))
    attack: Mapped[Decimal]=mapped_column(Numeric(30,0))
    status: Mapped[str]=mapped_column(String(20),default="active",index=True)
    created_by: Mapped[int]=mapped_column(BigInteger)
    created_at: Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)


class RPGSpawnedBossDamage(Base):
    __tablename__="rpg_spawned_boss_damage"
    boss_id: Mapped[int]=mapped_column(ForeignKey("rpg_spawned_bosses.id"),primary_key=True)
    user_id: Mapped[int]=mapped_column(BigInteger,primary_key=True)
    damage: Mapped[int]=mapped_column(BigInteger,default=0)


class GameSession(Base):
    __tablename__ = "game_sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger)
    game_type: Mapped[str] = mapped_column(String(30), index=True)
    host_id: Mapped[int] = mapped_column(BigInteger)
    players: Mapped[list] = mapped_column(JSON, default=list)
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="lobby", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class GameStat(Base):
    __tablename__ = "game_stats"
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    game_type: Mapped[str] = mapped_column(String(30), primary_key=True)
    played: Mapped[int] = mapped_column(Integer, default=0)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    losses: Mapped[int] = mapped_column(Integer, default=0)
    draws: Mapped[int] = mapped_column(Integer, default=0)
    xp: Mapped[int] = mapped_column(Integer, default=0)


class GameReward(Base):
    __tablename__ = "game_rewards"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("game_sessions.id"), index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    amount: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(String(40), default="win")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("session_id", "user_id", "reason", name="uq_game_reward_once"),)


class GiveawayClaim(Base):
    __tablename__ = "giveaway_claims"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    giveaway_id: Mapped[int] = mapped_column(ForeignKey("giveaways.id"), index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    prize: Mapped[str] = mapped_column(String(200))
    ticket_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, unique=True)
    ticket_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="opening", index=True)
    claimed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    rewarded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rewarded_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    __table_args__ = (UniqueConstraint("giveaway_id", "user_id", name="uq_giveaway_claim_winner"),)


class WebsiteAccount(Base):
    """Email/password identity for the WoodsClub services marketplace."""
    __tablename__ = "website_accounts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    first_name: Mapped[str] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80))
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WebsiteDiscordLink(Base):
    """One Discord identity linked to one WoodsClub website account."""
    __tablename__ = "website_discord_links"
    discord_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("website_accounts.id"), unique=True, index=True)
    discord_username: Mapped[str] = mapped_column(String(120))
    display_name: Mapped[str] = mapped_column(String(120))
    avatar: Mapped[str | None] = mapped_column(String(500), nullable=True)
    guilds: Mapped[list] = mapped_column(JSON, default=list)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WebsiteOrder(Base):
    """A website-created service request that is completed through Discord support."""
    __tablename__ = "website_orders"
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("website_accounts.id"), index=True)
    service_slug: Mapped[str] = mapped_column(String(60), index=True)
    service_name: Mapped[str] = mapped_column(String(120))
    requirements: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(40), default="awaiting_discord_ticket", index=True)
    discord_ticket_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class WebsiteOrderEvent(Base):
    """Auditable order status changes made by the customer or WoodsClub staff."""
    __tablename__ = "website_order_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("website_orders.id"), index=True)
    actor_account_id: Mapped[int | None] = mapped_column(ForeignKey("website_accounts.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WebsiteService(Base):
    """Owner-managed service catalogue for the WoodsClub marketplace."""
    __tablename__ = "website_services"
    slug: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(500), default="")
    icon: Mapped[str] = mapped_column(String(20), default="MORE")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)



class WebsitePackage(Base):
    """Owner-managed, unlimited package catalogue for each marketplace service."""
    __tablename__ = "website_packages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    service_slug: Mapped[str] = mapped_column(String(60), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(1000), default="")
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    badge: Mapped[str] = mapped_column(String(40), default="")
    billing_period: Mapped[str] = mapped_column(String(20), default="one_time")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SeasonalSale(Base):
    """Scheduled promotional campaigns with optional service/package targeting."""
    __tablename__ = "seasonal_sales"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(500), default="")
    discount_type: Mapped[str] = mapped_column(String(20), default="percent")
    discount_value: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=0)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    service_slugs: Mapped[list] = mapped_column(JSON, default=list)
    package_ids: Mapped[list] = mapped_column(JSON, default=list)
    banner_text: Mapped[str] = mapped_column(String(240), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
