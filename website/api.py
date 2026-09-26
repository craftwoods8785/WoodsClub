from datetime import datetime, timezone
from functools import wraps

from flask import Blueprint, jsonify, request, session

from database.core import SessionLocal
from database.models import EconomyAccount, PlayerProgress, PremiumUser, User
from .routes import manageable, guild_live

api = Blueprint("api", __name__, url_prefix="/api")


def api_login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("discord_user"):
            return jsonify(error="Authentication required.", login_url="/auth/login"), 401
        return view(*args, **kwargs)
    return wrapped


def _premium(uid):
    with SessionLocal() as db:
        row = db.get(PremiumUser, int(uid))
        if not row or not row.expires_at:
            return False
        expires_at = row.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return expires_at.astimezone(timezone.utc) > datetime.now(timezone.utc)


@api.get("/health")
def health():
    return jsonify(status="ok", service="WoodsClub API", version="1")


@api.get("/me")
@api_login_required
def me():
    u = session["discord_user"]
    uid = int(u["id"])
    with SessionLocal() as db:
        user = db.get(User, uid)
        account = db.get(EconomyAccount, uid)
        progress = db.get(PlayerProgress, uid)
    return jsonify(
        user={
            "id": uid,
            "username": (user.username if user else u.get("username")),
            "discord_username": (user.discord_username if user else None),
            "avatar": (user.avatar if user else u.get("avatar")),
        },
        economy={
            "wallet": int(account.balance or 0) if account else 0,
            "bank": int(account.bank or 0) if account else 0,
            "network": int((account.balance or 0) + (account.bank or 0)) if account else 0,
        },
        progression={
            "xp": int(progress.xp or 0) if progress else 0,
            "level": int(progress.level or 1) if progress else 1,
            "messages": int(progress.messages or 0) if progress else 0,
        },
        premium=_premium(uid),
    )


@api.get("/servers")
@api_login_required
def servers():
    result = []
    for guild in session["discord_user"].get("guilds", []):
        if not manageable(guild):
            continue
        live, _ = guild_live(guild["id"])
        result.append({
            "id": guild["id"],
            "name": guild.get("name"),
            "icon": guild.get("icon"),
            "owner": bool(guild.get("owner")),
            "permissions": guild.get("permissions"),
            "bot_present": bool(live),
            "member_count": (live or {}).get("approximate_member_count") or (live or {}).get("member_count"),
        })
    return jsonify(servers=result)


@api.get("/leaderboard")
def leaderboard():
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 100)
    except (TypeError, ValueError):
        limit = 50
    with SessionLocal() as db:
        rows = (
            db.query(User, EconomyAccount)
            .join(EconomyAccount, EconomyAccount.user_id == User.id)
            .order_by((EconomyAccount.balance + EconomyAccount.bank).desc(), User.id.asc())
            .limit(limit).all()
        )
        entries = []
        for position, (user, account) in enumerate(rows, 1):
            wallet = int(account.balance or 0)
            bank = int(account.bank or 0)
            entries.append({
                "rank": position,
                "username": user.username or user.discord_username or "Unknown User",
                "avatar": user.avatar,
                "wallet": wallet,
                "bank": bank,
                "network": wallet + bank,
            })
    return jsonify(leaderboard=entries)


@api.get("/status")
def status():
    return jsonify(
        status="online",
        website="https://woodsclub.onrender.com",
        discord="https://discord.gg/mXhtdxzkJ8",
    )
