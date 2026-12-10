"""Cross-server, five-round WoodsClub world boss event."""
import asyncio
import logging
from datetime import datetime, timezone, timedelta

import discord
from discord import app_commands
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert

from database.core import SessionLocal
from database.models import EconomyAccount, RPGGlobalBoss, RPGGlobalBossDamage
from bot.rpg import hit, profile, stats

log = logging.getLogger("woodsclub.rpg_boss")
IST = timezone(timedelta(hours=5, minutes=30))
ATTACK_ENERGY = 5

# (boss name, emoji, HP, first-place WC, second-place WC, third-place WC)
ROUNDS = (
    ("Ancient Forest Guardian", "🌳", 250_000, 50_000, 30_000, 10_000),
    ("Abyssal Dragon", "🐉", 400_000, 100_000, 75_000, 50_000),
    ("Titan of Ruin", "🗿", 600_000, 150_000, 125_000, 100_000),
    ("Eternal Nightmare", "👁️", 800_000, 200_000, 175_000, 150_000),
    ("World Devourer", "🌌", 1_000_000, 250_000, 225_000, 200_000),
)


def _today_key():
    return datetime.now(IST).date().isoformat()


def reset_global_boss():
    """Owner-triggered respawn: restart round 1 and clear today's contributions."""
    with SessionLocal() as db:
        state = _lock_and_get_state(db)
        today = _today_key()
        db.query(RPGGlobalBossDamage).filter_by(day_key=today).delete(synchronize_session=False)
        state.day_key = today
        state.round_number = 1
        state.boss_hp = ROUNDS[0][2]
        state.max_hp = ROUNDS[0][2]
        state.status = "active"
        db.commit()
        return ROUNDS[0][0], ROUNDS[0][2]


def _lock_and_get_state(db):
    """Create/lock the singleton row and roll it over at midnight India time."""
    dialect = db.bind.dialect.name
    if dialect == "sqlite":
        # Acquire the SQLite write lock before reading state. This serializes
        # all attacks, including attacks arriving from different guilds.
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        stmt = sqlite_insert(RPGGlobalBoss).values(
            event_id="global", day_key="", round_number=1,
            boss_hp=ROUNDS[0][2], max_hp=ROUNDS[0][2], status="active",
        ).on_conflict_do_nothing(index_elements=[RPGGlobalBoss.event_id])
    elif dialect == "postgresql":
        stmt = pg_insert(RPGGlobalBoss).values(
            event_id="global", day_key="", round_number=1,
            boss_hp=ROUNDS[0][2], max_hp=ROUNDS[0][2], status="active",
        ).on_conflict_do_nothing(index_elements=[RPGGlobalBoss.event_id])
    else:
        stmt = None

    if stmt is not None:
        db.execute(stmt)
    state = (
        db.query(RPGGlobalBoss)
        .filter_by(event_id="global")
        .with_for_update()
        .one_or_none()
    )
    if state is None:
        state = RPGGlobalBoss(
            event_id="global", day_key="", round_number=1,
            boss_hp=ROUNDS[0][2], max_hp=ROUNDS[0][2], status="active",
        )
        db.add(state)
        db.flush()

    today = _today_key()
    if state.day_key != today:
        state.day_key = today
        state.round_number = 1
        state.boss_hp = ROUNDS[0][2]
        state.max_hp = ROUNDS[0][2]
        state.status = "active"
    return state


def _leaderboard(db, day_key, round_number):
    return (
        db.query(RPGGlobalBossDamage)
        .filter_by(day_key=day_key, round_number=round_number)
        .order_by(RPGGlobalBossDamage.damage.desc(), RPGGlobalBossDamage.user_id.asc())
        .limit(3)
        .all()
    )


def _make_embed(state, extra="", leaderboard=()):
    if state.status == "completed":
        embed = discord.Embed(
            title="🏆 WoodsClub World Boss — All Rounds Cleared!",
            description="All **5 rounds** have been defeated. The next event begins at **12:00 AM IST**.",
            color=0xE8C98F,
        )
        if extra:
            embed.add_field(name="📢 Final Round Results", value=extra[:1024], inline=False)
        embed.set_footer(text="Global event • Daily reset: India Standard Time")
        return embed

    name, emoji, _, first, second, third = ROUNDS[state.round_number - 1]
    hp = max(0, int(state.boss_hp))
    maximum = int(state.max_hp)
    pct = (hp / maximum * 100) if maximum else 0
    filled = max(0, min(12, int(pct / 100 * 12)))
    bar = "🟩" * filled + "⬛" * (12 - filled)
    embed = discord.Embed(
        title=f"{emoji} WoodsClub Global Boss — Round {state.round_number}/5",
        description=(
            f"**{name}**\n"
            f"❤️ **{hp:,} / {maximum:,} HP** ({pct:.1f}%)\n"
            f"{bar}\n\n"
            "🌍 **One boss shared by every WoodsClub server.** "
            "Damage dealt in any server reduces this same HP."
        ),
        color=0xB91C1C,
    )
    embed.add_field(
        name="🏅 Round Rewards",
        value=f"🥇 **{first:,} WC**\n🥈 **{second:,} WC**\n🥉 **{third:,} WC**",
        inline=True,
    )
    embed.add_field(
        name="⚔️ Attack Cost",
        value=f"**{ATTACK_ENERGY} energy** • No cooldown",
        inline=True,
    )
    board = "\n".join(
        f"**#{place}** <@{user_id}> — **{damage:,}** damage"
        for place, (user_id, damage) in enumerate(leaderboard, 1)
    ) or "No damage recorded in this round yet."
    embed.add_field(name="🌍 Global Damage Leaderboard", value=board, inline=False)
    if extra:
        embed.add_field(name="📢 Latest Result", value=extra[:1024], inline=False)
    embed.set_footer(text="Global contribution leaderboard • Resets daily at 12:00 AM IST")
    return embed


def _read_state():
    with SessionLocal() as db:
        state = _lock_and_get_state(db)
        board = _leaderboard(db, state.day_key, state.round_number) if state.status == "active" else []
        result = (
            state.day_key, state.round_number, state.boss_hp, state.max_hp,
            state.status, [(row.user_id, row.damage) for row in board],
        )
        db.commit()
        return result


def _attack_boss(user_id):
    with SessionLocal() as db:
        state = _lock_and_get_state(db)
        if state.status != "active":
            db.commit()
            return {"error": "🏆 All five rounds are cleared for today. The event resets at midnight IST."}

        round_number = int(state.round_number)
        day_key = state.day_key
        contribution = db.get(RPGGlobalBossDamage, (day_key, round_number, user_id))
        now = datetime.now(timezone.utc)
        player = profile(db, user_id)
        if int(player.energy or 0) < ATTACK_ENERGY:
            db.rollback()
            return {"error": f"⚡ You need **{ATTACK_ENERGY} RPG energy** to attack. Restore energy with **/rpg rest** or **/rpg use**."}

        _, attack, _, speed = stats(db, player)
        damage, critical = hit(attack, 0, min(0.35, 0.05 + speed / 5000), 1.0)
        damage = min(int(damage), max(0, int(state.boss_hp)))
        if damage <= 0:
            db.rollback()
            return {"error": "This round has already been defeated. Run **/boss** to load the next round."}

        player.energy = int(player.energy or 0) - ATTACK_ENERGY
        if contribution is None:
            contribution = RPGGlobalBossDamage(
                day_key=day_key, round_number=round_number,
                user_id=user_id, damage=0, last_attack_at=now,
            )
            db.add(contribution)
        contribution.damage = int(contribution.damage or 0) + damage
        contribution.last_attack_at = now
        state.boss_hp = max(0, int(state.boss_hp) - damage)

        result = {
            "damage": damage,
            "critical": critical,
            "round": round_number,
            "remaining": int(state.boss_hp),
            "defeated": int(state.boss_hp) <= 0,
            "round_name": ROUNDS[round_number - 1][0],
        }

        if result["defeated"]:
            # Flush the final hitter contribution before calculating podium rewards.
            db.flush()
            winners = _leaderboard(db, day_key, round_number)
            rewards = ROUNDS[round_number - 1][3:]
            payout_lines = []
            for place, row in enumerate(winners[:3]):
                reward = int(rewards[place])
                account = db.get(EconomyAccount, row.user_id)
                if account is None:
                    account = EconomyAccount(user_id=row.user_id, balance=0, bank=0)
                    db.add(account)
                account.balance = int(account.balance or 0) + reward
                payout_lines.append(f"{('🥇', '🥈', '🥉')[place]} <@{row.user_id}> — **{reward:,} WC**")

            result["payouts"] = payout_lines or ["No eligible attackers earned a placement."]
            if round_number < 5:
                next_round = round_number + 1
                next_hp = ROUNDS[next_round - 1][2]
                state.round_number = next_round
                state.boss_hp = next_hp
                state.max_hp = next_hp
                state.status = "active"
                result["next_round"] = next_round
                result["next_hp"] = next_hp
            else:
                state.status = "completed"
                state.boss_hp = 0
                result["event_complete"] = True

        db.commit()
        return result


async def _current_embed(extra=""):
    data = await asyncio.to_thread(_read_state)
    day_key, round_number, hp, maximum, status, leaderboard = data

    class State:
        pass

    state = State()
    state.day_key = day_key
    state.round_number = round_number
    state.boss_hp = hp
    state.max_hp = maximum
    state.status = status
    return _make_embed(state, extra, leaderboard)


class GlobalBossView(discord.ui.View):
    def __init__(self):
        # Persistent view: old boss panels remain interactive after hours and restarts.
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Attack Boss",
        style=discord.ButtonStyle.danger,
        emoji="⚔️",
        custom_id="woodsclub:global_boss:attack",
    )
    async def attack(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            return await interaction.response.send_message("Use this command inside a WoodsClub server.", ephemeral=True)
        await interaction.response.defer()
        try:
            result = await asyncio.to_thread(_attack_boss, interaction.user.id)
        except Exception:
            log.exception("Global boss attack failed for user %s", interaction.user.id)
            return await interaction.followup.send(
                "❌ The boss attack could not be saved. No damage or energy was consumed. Please try again.",
                ephemeral=True,
            )

        if result.get("error"):
            return await interaction.followup.send(result["error"], ephemeral=True)

        lines = [
            f"⚔️ <@{interaction.user.id}> dealt **{result['damage']:,} damage**"
            + (" — 💥 **CRITICAL HIT!**" if result["critical"] else ""),
            f"❤️ Boss HP remaining: **{result['remaining']:,}**",
        ]
        if result.get("defeated"):
            lines.insert(0, f"🏆 **{result['round_name']} defeated!**")
            lines.append("**Round rewards:**\n" + "\n".join(result["payouts"]))
            if result.get("next_round"):
                lines.append(
                    f"➡️ **Round {result['next_round']} has started** with "
                    f"**{result['next_hp']:,} HP**. Every server now sees this boss."
                )
            elif result.get("event_complete"):
                lines.append("🌟 **All five rounds are complete!** A fresh Round 1 begins at midnight IST.")
        embed = await _current_embed("\n".join(lines))
        await interaction.edit_original_response(embed=embed, view=GlobalBossView())


def register_global_boss(bot):
    @bot.tree.command(name="boss", description="View and attack the shared five-round WoodsClub world boss")
    @app_commands.guild_only()
    async def boss_command(interaction: discord.Interaction):
        await interaction.response.defer()
        embed = await _current_embed()
        await interaction.followup.send(embed=embed, view=GlobalBossView())

    # Register the persistent component handler on every bot startup.
    bot.add_view(GlobalBossView())
