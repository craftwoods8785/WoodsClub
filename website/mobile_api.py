import hashlib
import random
import secrets
from datetime import datetime, timezone, timedelta
from functools import wraps
from urllib.parse import urlencode

import requests
from flask import Blueprint, jsonify, redirect, request

from shared.config import (
    DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET, DISCORD_TOKEN,
    MOBILE_REDIRECT_URI, WEB_URL, OWNER_ID,
)
from database.core import SessionLocal
from database.models import (
    AppNotification, AppNotificationRead, EconomyAccount, MobileAuthCode,
    MobileSession, MobileDevice, PlayerProgress, PremiumUser, User,
    Server, ServerConfig, SecurityConfig, LevelProfile, BankTransaction,
    ShopItem, InventoryItem, CustomCommand, Suggestion, Ticket, SiteSetting,
    AnalyticsEvent, AuditLog, Giveaway, Event, Birthday,
)
from website.notifications import _premium_active, create_notification

mobile_api = Blueprint("mobile_api", __name__, url_prefix="/api/v1/mobile")
DISCORD_API = "https://discord.com/api/v10"
APP_SCHEME = "woodsclub://auth"
SEASON_THEMES = {
    "default": {"label": "Classic WoodsClub", "emoji": "✦"},
    "winter": {"label": "Winter Wonderland", "emoji": "❄️"},
    "spring": {"label": "Spring Bloom", "emoji": "🌸"},
    "summer": {"label": "Summer Glow", "emoji": "☀️"},
    "autumn": {"label": "Autumn Leaves", "emoji": "🍂"},
}



def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _token_user(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        header = request.headers.get("Authorization", "")
        if not header.lower().startswith("bearer "):
            return jsonify(error="Authentication required."), 401
        raw = header.split(" ", 1)[1].strip()
        if not raw:
            return jsonify(error="Authentication required."), 401
        with SessionLocal() as db:
            row = db.query(MobileSession).filter_by(token_hash=_hash(raw)).first()
            if not row or _utc(row.expires_at) <= datetime.now(timezone.utc):
                return jsonify(error="Session expired. Please sign in again."), 401
            row.last_seen_at = datetime.now(timezone.utc)
            db.commit()
            request.woods_user_id = int(row.user_id)
        return view(*args, **kwargs)
    return wrapped


def _discord(method, path, **kwargs):
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bot {DISCORD_TOKEN}"
    headers.setdefault("Content-Type", "application/json")
    try:
        response = requests.request(method, DISCORD_API + path, headers=headers, timeout=15, **kwargs)
        if response.ok:
            return response.json()
    except requests.RequestException:
        pass
    return None


def _avatar(uid, avatar_hash, size=256):
    if not uid or not avatar_hash:
        return None
    ext = "gif" if str(avatar_hash).startswith("a_") else "png"
    return f"https://cdn.discordapp.com/avatars/{int(uid)}/{avatar_hash}.{ext}?size={size}"


def _icon(gid, icon_hash, size=256):
    if not gid or not icon_hash:
        return None
    ext = "gif" if str(icon_hash).startswith("a_") else "png"
    return f"https://cdn.discordapp.com/icons/{int(gid)}/{icon_hash}.{ext}?size={size}"


def _user_payload(db, uid):
    user = db.get(User, uid)
    account = db.get(EconomyAccount, uid)
    progress = db.get(PlayerProgress, uid)
    premium = db.get(PremiumUser, uid)
    expires = _utc(premium.expires_at).isoformat() if premium and premium.expires_at else None
    return {
        "username": user.username if user else "Woods Member",
        "discord_username": user.discord_username if user else None,
        "avatar": _avatar(uid, user.avatar if user else None),
        "economy": {
            "wallet": int(account.balance or 0) if account else 0,
            "bank": int(account.bank or 0) if account else 0,
            "network": int((account.balance or 0) + (account.bank or 0)) if account else 0,
        },
        "progression": {
            "xp": int(progress.xp or 0) if progress else 0,
            "level": int(progress.level or 1) if progress else 1,
            "messages": int(progress.messages or 0) if progress else 0,
        },
        "premium": {
            "active": _premium_active(db, uid),
            "expires_at": expires,
        },
        "owner": int(uid) == int(OWNER_ID),
    }


def _manageable_servers(uid):
    # Build candidates from both durable DB inventory and Discord's live bot
    # guild list so newly joined servers appear without a bot restart.
    with SessionLocal() as db:
        guild_rows = db.query(Server).order_by(Server.name.asc()).all()
    known = {int(x.id): x for x in guild_rows}
    # The bot token cannot use the OAuth-only /users/@me/guilds endpoint.
    # The durable Server table is populated by the Discord bot on_ready/on_guild_join.
    # Use it as the authoritative inventory, then verify each guild directly.
    result = []
    for gid, row in known.items():
        g = _discord("GET", f"/guilds/{gid}?with_counts=true") or {}
        if not g:
            continue
        owner_id = int(g.get("owner_id") or getattr(row, "owner_id", 0) or 0)
        owner = owner_id == int(uid)

        # Owners do not need a member-role lookup; this also makes the mobile
        # server list reliable even when Discord temporarily fails that lookup.
        if owner:
            administrator = True
            manage_guild = True
        else:
            member = _discord("GET", f"/guilds/{gid}/members/{uid}")
            if not member:
                continue
            roles = _discord("GET", f"/guilds/{gid}/roles") or []
            role_map = {str(x["id"]): int(x.get("permissions", 0) or 0) for x in roles}
            permissions = 0
            for rid in member.get("roles", []):
                permissions |= role_map.get(str(rid), 0)
            administrator = bool(permissions & 0x8)
            manage_guild = bool(permissions & 0x20)
        if not (owner or administrator or manage_guild):
            continue
        result.append({
            "key": str(gid),
            "name": g.get("name") or getattr(row, "name", None) or "Server",
            "icon": _icon(gid, g.get("icon") or getattr(row, "icon", None)),
            "owner": owner,
            "permissions": {"administrator": administrator, "manage_guild": manage_guild},
            "bot_present": True,
            "member_count": int(g.get("approximate_member_count") or g.get("member_count") or 0),
        })
    result.sort(key=lambda x: (x["name"].lower(), int(x["key"])))
    return result


def _server_access(uid, gid):
    return next((x for x in _manageable_servers(uid) if int(x["key"]) == int(gid)), None)


def _channels(gid):
    rows = _discord("GET", f"/guilds/{gid}/channels") or []
    return [{
        "key": str(x["id"]),
        "name": x.get("name", "channel"),
        "type": int(x.get("type", 0)),
        "category": x.get("parent_id"),
    } for x in rows]


def _roles(gid):
    rows = _discord("GET", f"/guilds/{gid}/roles") or []
    return [{
        "key": str(x["id"]),
        "name": x.get("name", "@everyone"),
        "position": int(x.get("position", 0)),
        "color": int(x.get("color", 0)),
        "managed": bool(x.get("managed", False)),
    } for x in rows]


def _safe_feature_config(c, sec, feature, premium):
    data = c.custom_data or {}
    if feature == "welcome":
        e = c.welcome_embed or {}
        return {"enabled": c.welcome_enabled, "channel": str(c.welcome_channel or ""), "message": c.welcome_message,
                "embed": e if premium else None}
    if feature == "leave":
        e = c.leave_embed or {}
        return {"enabled": c.leave_enabled, "channel": str(c.leave_channel or ""), "message": c.leave_message,
                "embed": e if premium else None}
    if feature == "moderation":
        return {"log_channel": str(data.get("mod_log_channel") or ""), "warn_dm": bool(data.get("warn_dm"))}
    if feature == "automod":
        return {"enabled": c.automod_enabled, "anti_spam": c.anti_spam, "anti_links": c.anti_links}
    if feature == "security":
        return {"security_level": c.security_level, "verification_level": sec.verification_level,
                "raid_protection": sec.raid_protection, "invite_filter": sec.invite_filter,
                "mention_limit": sec.mention_limit}
    if feature in {"suggestions", "polls", "announcements"}:
        key = {"suggestions":"suggestion_channel","polls":"poll_channel","announcements":"announcement_channel"}[feature]
        return {"channel": str(getattr(c, key, None) or data.get(key) or "")}
    if feature == "levels":
        return {"enabled": bool(data.get("xp_enabled", True)), "xp_per_message": int(data.get("xp_per_message", 10))}
    if feature == "general":
        return {"public_page": bool(c.public_page)}
    if feature == "tickets":
        t = data.get("tickets", {}) if isinstance(data.get("tickets", {}), dict) else {}
        out = dict(t)
        out.update({"enabled": c.ticket_enabled, "description": c.ticket_description,
                    "title": c.ticket_title, "category": str(c.ticket_category or "")})
        if not premium:
            for k in ("header","footer","color","button_text","support_roles","transcript_channel","ai_enabled","claim_enabled"):
                out.pop(k, None)
        return out
    if feature == "ai":
        return data.get("friday_ai", {}) if premium else {"locked": True}
    return {}


def _apply_feature(c, sec, feature, payload, premium):
    data = dict(c.custom_data or {})
    if feature == "welcome":
        c.welcome_enabled = bool(payload.get("enabled", c.welcome_enabled))
        if "channel" in payload:
            channel_value = str(payload.get("channel") or "").strip()
            if not channel_value:
                c.welcome_channel = None
            elif channel_value.isdigit():
                c.welcome_channel = int(channel_value)
        c.welcome_message = str(payload.get("message", c.welcome_message))[:4000]
        if premium and isinstance(payload.get("embed"), dict):
            c.welcome_embed = payload["embed"]
    elif feature == "leave":
        c.leave_enabled = bool(payload.get("enabled", c.leave_enabled))
        if "channel" in payload:
            channel_value = str(payload.get("channel") or "").strip()
            if not channel_value:
                c.leave_channel = None
            elif channel_value.isdigit():
                c.leave_channel = int(channel_value)
        c.leave_message = str(payload.get("message", c.leave_message))[:4000]
        if premium and isinstance(payload.get("embed"), dict):
            c.leave_embed = payload["embed"]
    elif feature == "moderation":
        data["mod_log_channel"] = payload.get("log_channel") if str(payload.get("log_channel","")).isdigit() else ""
        data["warn_dm"] = bool(payload.get("warn_dm"))
    elif feature == "automod":
        c.automod_enabled = bool(payload.get("enabled", c.automod_enabled))
        c.anti_spam = bool(payload.get("anti_spam", c.anti_spam))
        c.anti_links = bool(payload.get("anti_links", c.anti_links))
    elif feature == "security":
        c.security_level = str(payload.get("security_level", c.security_level))[:30]
        sec.verification_level = str(payload.get("verification_level", sec.verification_level))[:30]
        sec.raid_protection = bool(payload.get("raid_protection"))
        sec.invite_filter = bool(payload.get("invite_filter"))
        sec.mention_limit = max(1, min(int(payload.get("mention_limit", sec.mention_limit)), 100))
    elif feature in {"suggestions","polls","announcements"}:
        key = {"suggestions":"suggestion_channel","polls":"poll_channel","announcements":"announcement_channel"}[feature]
        value = payload.get("channel")
        if key == "suggestion_channel":
            c.suggestion_channel = int(value) if str(value).isdigit() else None
        elif key == "announcement_channel":
            c.announcement_channel = int(value) if str(value).isdigit() else None
        else:
            data[key] = value if str(value).isdigit() else ""
    elif feature == "levels":
        data["xp_enabled"] = bool(payload.get("enabled", True))
        data["xp_per_message"] = max(1, min(int(payload.get("xp_per_message", 10)), 1000))
    elif feature == "general":
        c.public_page = bool(payload.get("public_page", c.public_page))
    elif feature == "tickets":
        c.ticket_enabled = bool(payload.get("enabled", c.ticket_enabled))
        c.ticket_title = str(payload.get("title", c.ticket_title))[:200]
        c.ticket_description = str(payload.get("description", c.ticket_description))[:4096]
        if "category" in payload:
            c.ticket_category = int(payload["category"]) if str(payload["category"]).isdigit() else None
        t = dict(data.get("tickets", {}) or {})
        allowed = {"definitions","dropdown_enabled","panel_channel","header","color","button_text","footer","support_roles","transcript_channel","ai_enabled","claim_enabled"}
        for k in allowed:
            if k in payload and (premium or k in {"definitions","dropdown_enabled","panel_channel"}):
                t[k] = payload[k]
        if not premium:
            t.pop("header", None); t.pop("footer", None); t.pop("color", None); t.pop("button_text", None)
            t.pop("support_roles", None); t.pop("transcript_channel", None); t.pop("ai_enabled", None); t.pop("claim_enabled", None)
        data["tickets"] = t
    elif feature == "ai" and premium:
        data["friday_ai"] = payload
    c.custom_data = data


@mobile_api.get("/auth/start")
def auth_start():
    if not DISCORD_CLIENT_ID or not DISCORD_CLIENT_SECRET:
        return jsonify(error="Discord OAuth is not configured."), 503
    state = secrets.token_urlsafe(32)
    with SessionLocal() as db:
        db.add(MobileAuthCode(code_hash=_hash(state), user_id=0,
                              expires_at=datetime.now(timezone.utc) + timedelta(minutes=10)))
        db.commit()
    params = {"client_id": DISCORD_CLIENT_ID, "redirect_uri": MOBILE_REDIRECT_URI,
              "response_type": "code", "scope": "identify guilds", "state": state}
    return jsonify(authorization_url="https://discord.com/oauth2/authorize?" + urlencode(params))


@mobile_api.get("/auth/callback")
def auth_callback():
    state, code = request.args.get("state", ""), request.args.get("code", "")
    if not state or not code:
        return "WoodsClub mobile sign-in was cancelled or incomplete.", 400
    with SessionLocal() as db:
        row = db.query(MobileAuthCode).filter_by(code_hash=_hash(state), user_id=0, used=False).first()
        if not row or _utc(row.expires_at) <= datetime.now(timezone.utc):
            return "Invalid or expired mobile sign-in request.", 400
        row.used = True
        db.commit()
    token = requests.post("https://discord.com/api/oauth2/token", data={
        "client_id": DISCORD_CLIENT_ID, "client_secret": DISCORD_CLIENT_SECRET,
        "grant_type": "authorization_code", "code": code, "redirect_uri": MOBILE_REDIRECT_URI,
    }, timeout=15)
    if not token.ok:
        return "Discord sign-in could not be completed.", 502
    access = token.json().get("access_token")
    if not access:
        return "Discord did not return an access token.", 502
    me = requests.get(DISCORD_API + "/users/@me", headers={"Authorization": f"Bearer {access}"}, timeout=15)
    if not me.ok:
        return "Discord account information could not be loaded.", 502
    user = me.json(); uid = int(user["id"])
    display_name = user.get("global_name") or user.get("username") or "Woods Member"

    # Refresh the mobile user's manageable-server inventory directly from
    # Discord OAuth while we still have the user's access token. This avoids
    # depending on a bot restart before a newly joined server appears.
    try:
        oauth_guilds = requests.get(
            DISCORD_API + "/users/@me/guilds?with_counts=true",
            headers={"Authorization": f"Bearer {access}"},
            timeout=15,
        )
        if oauth_guilds.ok:
            with SessionLocal() as db:
                for g in oauth_guilds.json() or []:
                    try:
                        gid = int(g.get("id"))
                        permissions = int(g.get("permissions", 0) or 0)
                    except (TypeError, ValueError):
                        continue
                    owner = bool(g.get("owner")) or int(g.get("owner_id") or 0) == uid
                    if not (owner or (permissions & 0x8) or (permissions & 0x20)):
                        continue
                    db.merge(Server(
                        id=gid,
                        name=g.get("name") or "Server",
                        owner_id=int(g.get("owner_id") or (uid if owner else 0)),
                        icon=g.get("icon"),
                    ))
                    db.merge(ServerConfig(guild_id=gid))
                    db.merge(SecurityConfig(guild_id=gid))
                db.commit()
    except Exception:
        # OAuth sign-in must still succeed if the optional inventory refresh
        # is temporarily unavailable.
        pass

    with SessionLocal() as db:
        row = db.get(User, uid)
        if row:
            row.username = display_name; row.discord_username = user.get("username")
            row.avatar = user.get("avatar"); row.profile_fetched_at = datetime.now(timezone.utc)
        else:
            db.add(User(id=uid, username=display_name, discord_username=user.get("username"),
                        avatar=user.get("avatar"), profile_fetched_at=datetime.now(timezone.utc)))
        if not db.get(EconomyAccount, uid):
            db.add(EconomyAccount(user_id=uid, balance=0, bank=0))
        db.commit()
        one_time = secrets.token_urlsafe(48)
        db.add(MobileAuthCode(code_hash=_hash(one_time), user_id=uid,
                              expires_at=datetime.now(timezone.utc) + timedelta(minutes=2)))
        db.commit()
    return redirect(APP_SCHEME + "?code=" + one_time)


@mobile_api.post("/auth/exchange")
def auth_exchange():
    payload = request.get_json(silent=True) or {}
    code = str(payload.get("code", "")).strip()
    if not code:
        return jsonify(error="Missing sign-in code."), 400
    with SessionLocal() as db:
        row = db.query(MobileAuthCode).filter_by(code_hash=_hash(code), used=False).first()
        if not row or row.user_id == 0 or _utc(row.expires_at) <= datetime.now(timezone.utc):
            return jsonify(error="Invalid or expired sign-in code."), 401
        uid = int(row.user_id); row.used = True
        raw_token = secrets.token_urlsafe(64)
        db.add(MobileSession(token_hash=_hash(raw_token), user_id=uid,
                             expires_at=datetime.now(timezone.utc) + timedelta(days=60)))
        user = db.get(User, uid); premium = _premium_active(db, uid); db.commit()
    return jsonify(token=raw_token, expires_in=5184000,
                   user={"username": user.username if user else "Woods Member",
                         "discord_username": user.discord_username if user else None,
                         "avatar": _avatar(uid, user.avatar if user else None)},
                   premium=premium)


@mobile_api.get("/theme")
def mobile_get_theme():
    with SessionLocal() as db:
        row = db.get(SiteSetting, "seasonal_theme")
        selected = row.value if row and row.value in SEASON_THEMES else "default"
    return jsonify(theme=selected, themes=SEASON_THEMES)


@mobile_api.post("/admin/theme")
@_token_user
def mobile_set_theme():
    if int(request.woods_user_id) != int(OWNER_ID):
        return jsonify(error="Owner access required."), 403
    data = request.get_json(silent=True) or {}
    selected = str(data.get("theme", "default")).strip().lower()
    if selected not in SEASON_THEMES:
        return jsonify(error="Invalid seasonal theme."), 400
    with SessionLocal() as db:
        setting = db.get(SiteSetting, "seasonal_theme")
        if setting is None:
            db.add(SiteSetting(key="seasonal_theme", value=selected))
        else:
            setting.value = selected
        db.commit()
    return jsonify(ok=True, theme=selected, label=SEASON_THEMES[selected]["label"])


@mobile_api.get("/admin")
@_token_user
def mobile_admin():
    if int(request.woods_user_id) != int(OWNER_ID):
        return jsonify(error="Owner access required."), 403
    with SessionLocal() as db:
        notifications = db.query(AppNotification).order_by(AppNotification.created_at.desc()).limit(50).all()
        items = db.query(ShopItem).order_by(ShopItem.name.asc()).all()
        accounts = db.query(EconomyAccount).all()
        return jsonify(
            owner=True,
            users=db.query(User).count(),
            premium_users=db.query(PremiumUser).count(),
            global_accounts=db.query(EconomyAccount).count(),
            total_circulation=sum(int(x.balance or 0) for x in accounts),
            installed_devices=db.query(MobileDevice).filter(MobileDevice.active.is_(True)).count(),
            shop=[{
                "id": x.id,
                "name": x.name,
                "description": x.description,
                "price": int(x.price),
                "stock": int(x.stock),
            } for x in items],
            notifications=[{
                "id": x.id,
                "title": x.title,
                "message": x.message,
                "audience": x.audience,
                "category": x.category,
                "created_at": _utc(x.created_at).isoformat() if x.created_at else None,
            } for x in notifications],
        )


@mobile_api.post("/admin/shop")
@_token_user
def mobile_admin_shop_create():
    if int(request.woods_user_id) != int(OWNER_ID):
        return jsonify(error="Owner access required."), 403
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name", "")).strip()[:100]
    description = str(payload.get("description", "")).strip()[:4000]
    try:
        price = max(0, int(payload.get("price", 0)))
        stock = int(payload.get("stock", -1))
        category = str(payload.get("category", "other")).strip().lower()
        food_restore = max(0, min(100, int(payload.get("food_restore", 0) or 0))) if category == "food" else 0
    except (TypeError, ValueError):
        return jsonify(error="Price and stock must be valid numbers."), 400
    if not name:
        return jsonify(error="Item name is required."), 400
    with SessionLocal() as db:
        if db.query(ShopItem).filter_by(name=name).first():
            return jsonify(error="An item with that name already exists."), 400
        row = ShopItem(name=name, description=description, price=price, stock=stock, category=category if category in {"food","weapon","other"} else "other", food_restore=food_restore)
        db.add(row); db.commit()
        return jsonify(status="ok", id=row.id)


@mobile_api.put("/admin/shop/<int:item_id>")
@_token_user
def mobile_admin_shop_edit(item_id):
    if int(request.woods_user_id) != int(OWNER_ID):
        return jsonify(error="Owner access required."), 403
    payload = request.get_json(silent=True) or {}
    with SessionLocal() as db:
        row = db.get(ShopItem, item_id)
        if not row:
            return jsonify(error="Shop item not found."), 404
        name = str(payload.get("name", row.name)).strip()[:100] or row.name
        try:
            price = max(0, int(payload.get("price", row.price)))
            stock = int(payload.get("stock", row.stock))
        except (TypeError, ValueError):
            return jsonify(error="Price and stock must be valid numbers."), 400
        duplicate = db.query(ShopItem).filter(ShopItem.name == name, ShopItem.id != item_id).first()
        if duplicate:
            return jsonify(error="An item with that name already exists."), 400
        category = str(payload.get("category", row.category or "other")).strip().lower()
        row.name = name; row.description = str(payload.get("description", row.description)).strip()[:4000]
        row.price = price; row.stock = stock; row.category = category if category in {"food","weapon","other"} else "other"
        try: row.food_restore = max(0, min(100, int(payload.get("food_restore", row.food_restore or 0) or 0))) if row.category == "food" else 0
        except (TypeError, ValueError): return jsonify(error="Food restore must be a valid number."), 400
        db.commit()
        return jsonify(status="ok")


@mobile_api.delete("/admin/shop/<int:item_id>")
@_token_user
def mobile_admin_shop_delete(item_id):
    if int(request.woods_user_id) != int(OWNER_ID):
        return jsonify(error="Owner access required."), 403
    with SessionLocal() as db:
        row = db.get(ShopItem, item_id)
        if row:
            db.delete(row); db.commit()
        return jsonify(status="ok")


@mobile_api.post("/admin/premium")
@_token_user
def mobile_admin_premium():
    if int(request.woods_user_id) != int(OWNER_ID):
        return jsonify(error="Owner access required."), 403
    payload = request.get_json(silent=True) or {}
    try:
        uid = int(str(payload.get("user_id", "")).strip())
        days = max(1, int(payload.get("days", 30)))
    except (TypeError, ValueError):
        return jsonify(error="Discord user ID and duration must be valid."), 400
    with SessionLocal() as db:
        row = db.get(PremiumUser, uid)
        now = datetime.now(timezone.utc)
        if row and row.expires_at:
            start = _utc(row.expires_at)
            if start < now: start = now
            row.expires_at = start + timedelta(days=days)
        elif row:
            row.expires_at = now + timedelta(days=days)
        else:
            db.add(PremiumUser(user_id=uid, expires_at=now + timedelta(days=days)))
        db.commit()
    return jsonify(status="ok", user_id=str(uid), days=days)


@mobile_api.post("/admin/notifications")
@_token_user
def mobile_admin_notification_create():
    if int(request.woods_user_id) != int(OWNER_ID):
        return jsonify(error="Owner access required."), 403
    payload = request.get_json(silent=True) or {}
    audience = str(payload.get("audience", "all")).strip().lower()
    if audience not in {"all", "premium", "free"}:
        return jsonify(error="Audience must be all, premium or free."), 400
    title = str(payload.get("title", "")).strip()
    message = str(payload.get("message", "")).strip()
    action_url = str(payload.get("action_url", "")).strip()[:500] or None
    if not title or not message:
        return jsonify(error="Notification title and message are required."), 400
    try:
        notification_id, recipients, pushed = create_notification(
            title=title,
            message=message,
            audience=audience,
            category="announcement",
            created_by=int(request.woods_user_id),
            action_url=action_url,
        )
        return jsonify(status="ok", notification_id=notification_id, recipients=recipients, pushed=pushed)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except Exception:
        return jsonify(error="Could not create notification."), 500


@mobile_api.get("/me")
@_token_user
def mobile_me():
    with SessionLocal() as db:
        return jsonify(**_user_payload(db, request.woods_user_id))


@mobile_api.get("/servers")
@_token_user
def mobile_servers():
    return jsonify(servers=_manageable_servers(request.woods_user_id))


@mobile_api.get("/servers/<int:gid>")
@_token_user
def mobile_server(gid):
    uid = request.woods_user_id
    access = _server_access(uid, gid)
    if not access:
        return jsonify(error="You do not have permission to manage this server."), 403
    with SessionLocal() as db:
        c = db.get(ServerConfig, gid) or ServerConfig(guild_id=gid)
        sec = db.get(SecurityConfig, gid) or SecurityConfig(guild_id=gid)
        stats = {
            "members": access.get("member_count") or 0,
            "open_tickets": db.query(Ticket).filter_by(guild_id=gid, status="open").count(),
            "pending_suggestions": db.query(Suggestion).filter_by(guild_id=gid, status="pending").count(),
            "activity": db.query(AnalyticsEvent).filter_by(guild_id=gid).count(),
        }
        premium = _premium_active(db, uid)
        return jsonify(server=access, stats=stats, premium=premium,
                       channels=_channels(gid), roles=_roles(gid))


@mobile_api.get("/servers/<int:gid>/features/<feature>")
@_token_user
def mobile_feature_get(gid, feature):
    allowed = {"welcome","leave","moderation","automod","security","tickets","suggestions","polls",
               "announcements","levels","roles","general","ai","custom-commands","giveaways","events",
               "birthdays","analytics","audit","leaderboard"}
    if feature not in allowed:
        return jsonify(error="Unknown feature."), 404
    if not _server_access(request.woods_user_id, gid):
        return jsonify(error="Permission denied."), 403
    if feature == "leaderboard":
        return _server_leaderboard(gid)
    if feature in {"roles","custom-commands","giveaways","events","birthdays","analytics","audit","suggestions","polls","tickets"}:
        records = _managed_records(gid, feature)
        if feature in {"suggestions","polls","tickets"}:
            with SessionLocal() as db:
                c = db.get(ServerConfig, gid) or ServerConfig(guild_id=gid)
                sec = db.get(SecurityConfig, gid) or SecurityConfig(guild_id=gid)
                premium = _premium_active(db, request.woods_user_id)
                return jsonify(
                    feature=feature,
                    premium=premium,
                    config=_safe_feature_config(c, sec, feature, premium),
                    channels=_channels(gid),
                    roles=_roles(gid),
                    records=records,
                )
        return jsonify(feature=feature, records=records)
    with SessionLocal() as db:
        c = db.get(ServerConfig, gid) or ServerConfig(guild_id=gid)
        sec = db.get(SecurityConfig, gid) or SecurityConfig(guild_id=gid)
        premium = _premium_active(db, request.woods_user_id)
        return jsonify(feature=feature, premium=premium, config=_safe_feature_config(c, sec, feature, premium),
                       channels=_channels(gid), roles=_roles(gid))


@mobile_api.put("/servers/<int:gid>/features/<feature>")
@_token_user
def mobile_feature_put(gid, feature):
    if feature not in {"welcome","leave","moderation","automod","security","tickets","suggestions","polls",
                       "announcements","levels","general","ai"}:
        return jsonify(error="This feature is read-only or unsupported from mobile."), 400
    if not _server_access(request.woods_user_id, gid):
        return jsonify(error="Permission denied."), 403
    payload = request.get_json(silent=True) or {}
    with SessionLocal() as db:
        c = db.get(ServerConfig, gid) or ServerConfig(guild_id=gid)
        sec = db.get(SecurityConfig, gid) or SecurityConfig(guild_id=gid)
        premium = _premium_active(db, request.woods_user_id)
        if feature == "ai" and not premium:
            return jsonify(error="FRIDAY AI is a Premium-only feature."), 403
        _apply_feature(c, sec, feature, payload, premium)
        if feature == "tickets" and premium:
            ticket_data = dict(c.custom_data or {})
            ticket_settings = dict(ticket_data.get("tickets", {}) or {})
            ticket_settings["manager_id"] = int(request.woods_user_id)
            ticket_data["tickets"] = ticket_settings
            c.custom_data = ticket_data
        db.add(c); db.add(sec); db.commit()
        return jsonify(status="ok", feature=feature, config=_safe_feature_config(c, sec, feature, premium))


def _managed_records(gid, feature):
    with SessionLocal() as db:
        if feature == "roles":
            data = _roles(gid)
        elif feature == "custom-commands":
            rows = db.query(CustomCommand).filter_by(guild_id=gid).order_by(CustomCommand.trigger).limit(200).all()
            data = [{"id":x.id,"trigger":x.trigger,"response":x.response,"enabled":x.enabled} for x in rows]
        elif feature == "giveaways":
            rows = db.query(Giveaway).filter_by(guild_id=gid).order_by(Giveaway.id.desc()).limit(100).all()
            data = [{"id":x.id,"prize":x.prize,"status":x.status,"winners":x.winners,
                     "channel_id":str(x.channel_id),"ends_at":_utc(x.ends_at).isoformat() if x.ends_at else None} for x in rows]
        elif feature == "events":
            rows = db.query(Event).filter_by(guild_id=gid).order_by(Event.starts_at.asc()).limit(100).all()
            data = [{"id":x.id,"title":x.title,"description":x.description,"channel_id":str(x.channel_id or ""),
                     "starts_at":_utc(x.starts_at).isoformat() if x.starts_at else None} for x in rows]
        elif feature == "birthdays":
            rows = db.query(Birthday).filter_by(guild_id=gid).order_by(Birthday.month, Birthday.day).limit(200).all()
            data = [{"user_id":str(x.user_id),"month":x.month,"day":x.day} for x in rows]
        elif feature == "suggestions":
            rows = db.query(Suggestion).filter_by(guild_id=gid).order_by(Suggestion.id.desc()).limit(100).all()
            data = [{"id":x.id,"user_id":str(x.user_id),"content":x.content,"status":x.status,
                     "created_at":_utc(x.created_at).isoformat() if x.created_at else None} for x in rows]
        elif feature == "polls":
            Poll = __import__("database.models", fromlist=["Poll"]).Poll
            rows = db.query(Poll).filter_by(guild_id=gid).order_by(Poll.id.desc()).limit(100).all()
            data = [{"id":x.id,"question":x.question,"options":x.options,"votes":x.votes,"active":x.active,
                     "channel_id":str(x.channel_id),"message_id":str(x.message_id)} for x in rows]
        elif feature == "tickets":
            rows = db.query(Ticket).filter_by(guild_id=gid).order_by(Ticket.id.desc()).limit(100).all()
            data = [{"id":x.id,"channel_id":str(x.channel_id),"user_id":str(x.user_id),"status":x.status,
                     "claimed_by":str(x.claimed_by or ""),"created_at":_utc(x.created_at).isoformat() if x.created_at else None} for x in rows]
        elif feature == "analytics":
            rows = db.query(AnalyticsEvent).filter_by(guild_id=gid).order_by(AnalyticsEvent.created_at.desc()).limit(100).all()
            data = [{"event":x.event,"user_id":str(x.user_id or ""),"created_at":_utc(x.created_at).isoformat() if x.created_at else None} for x in rows]
        elif feature == "audit":
            rows = db.query(AuditLog).filter_by(guild_id=gid).order_by(AuditLog.created_at.desc()).limit(100).all()
            data = [{"action":x.action,"actor_id":str(x.actor_id),"details":x.details,
                     "created_at":_utc(x.created_at).isoformat() if x.created_at else None} for x in rows]
        else:
            data = []
        return data


def _server_leaderboard(gid):
    with SessionLocal() as db:
        rows = db.query(LevelProfile).filter_by(guild_id=gid).order_by(
            LevelProfile.level.desc(), LevelProfile.xp.desc(), LevelProfile.user_id.asc()
        ).limit(100).all()
        data = []
        for rank, row in enumerate(rows, 1):
            u = db.get(User, row.user_id)
            data.append({"rank":rank,"username":u.username if u else "Unknown User",
                         "avatar":_avatar(row.user_id, u.avatar if u else None),
                         "level":int(row.level or 0),"xp":int(row.xp or 0),"messages":int(row.messages or 0)})
        return jsonify(scope="server", guild_id=str(gid), leaderboard=data)


def _refresh_leaderboard_users(db, users):
    """Backfill Discord identities for economy users who never logged into web/app."""
    now = datetime.now(timezone.utc)
    refresh_after = now - timedelta(hours=24)

    for uid, user in users.items():
        if user and user.profile_fetched_at:
            fetched_at = _utc(user.profile_fetched_at)
            needs_refresh = fetched_at < refresh_after
        else:
            needs_refresh = True

        placeholder = bool(
            user and (
                not user.username
                or user.username in {"Member", "Discord Member", "Unknown User"}
            )
        )
        if user and not needs_refresh and not placeholder:
            continue

        profile = _discord("GET", f"/users/{uid}")
        if profile:
            # The mobile leaderboard's username field is the actual Discord
            # username, not a local WoodsClub account/display-name value.
            discord_username = profile.get("username")
            display_name = discord_username or profile.get("global_name") or "Unknown User"
            avatar_hash = profile.get("avatar")

            if user:
                user.username = display_name
                user.discord_username = discord_username
                user.avatar = avatar_hash
                user.profile_fetched_at = now
            else:
                user = User(
                    id=uid,
                    username=display_name,
                    discord_username=discord_username,
                    avatar=avatar_hash,
                    profile_fetched_at=now,
                )
                db.add(user)
                users[uid] = user
        elif user is None:
            # Cache an unresolved/deleted Discord account so the endpoint does
            # not make another API request on every leaderboard refresh.
            user = User(
                id=uid,
                username="Unknown User",
                discord_username=None,
                avatar=None,
                profile_fetched_at=now,
            )
            db.add(user)
            users[uid] = user


@mobile_api.get("/leaderboard")
@_token_user
def mobile_leaderboard():
    with SessionLocal() as db:
        accounts = db.query(EconomyAccount).all()
        # Network = wallet + bank. Sort descending by Network, then by user ID
        # so equal balances always have a stable order.
        accounts.sort(key=lambda x: (-int(x.balance or 0) - int(x.bank or 0), int(x.user_id)))
        rows = accounts[:100]
        ids = [int(x.user_id) for x in rows]
        users = {x.id: x for x in db.query(User).filter(User.id.in_(ids)).all()} if ids else {}

        # A Discord user does not need to have logged into WoodsClub before
        # appearing in the economy leaderboard. Backfill missing identities
        # directly from Discord and cache them in the shared users table.
        _refresh_leaderboard_users(db, users)
        try:
            db.commit()
        except Exception:
            db.rollback()

        data = []
        for rank, a in enumerate(rows, 1):
            u = users.get(int(a.user_id))
            wallet = int(a.balance or 0)
            bank = int(a.bank or 0)
            data.append({
                "rank": rank,
                "username": u.username if u else "Unknown User",
                "discord_username": u.discord_username if u else None,
                "avatar": _avatar(a.user_id, u.avatar if u else None),
                "wallet": wallet,
                "bank": bank,
                "network": wallet + bank,
            })
        return jsonify(scope="global", leaderboard=data)


@mobile_api.get("/bank/history")
@_token_user
def bank_history():
    with SessionLocal() as db:
        rows=db.query(BankTransaction).filter_by(user_id=request.woods_user_id).order_by(BankTransaction.created_at.desc()).limit(100).all()
        return jsonify(history=[{"type":x.transaction_type,"amount":int(x.amount),"balance_after":int(x.balance_after),
                                "created_at":_utc(x.created_at).isoformat()} for x in rows])


@mobile_api.get("/shop")
@_token_user
def shop():
    with SessionLocal() as db:
        items=db.query(ShopItem).order_by(ShopItem.price.asc()).all()
        return jsonify(items=[{"id":x.id,"name":x.name,"description":x.description,"price":int(x.price),"stock":int(x.stock),"category":x.category or "other","food_restore":int(x.food_restore or 0)} for x in items])


@mobile_api.get("/inventory")
@_token_user
def inventory():
    with SessionLocal() as db:
        rows=db.query(InventoryItem).filter_by(user_id=request.woods_user_id).all()
        items=[]
        for x in rows:
            item=db.get(ShopItem,x.item_id)
            if item: items.append({"id":x.id,"item_id":item.id,"name":item.name,"quantity":int(x.quantity),"category":item.category or "other","food_restore":int(item.food_restore or 0)})
        return jsonify(items=items)



def _mobile_audit(db, gid, uid, action, details=""):
    db.add(AuditLog(guild_id=gid, actor_id=uid, action=action[:100], details=details[:4000]))


def _discord_member_payload(gid, member):
    uid = int(member.get("user", {}).get("id", 0) or 0)
    user = member.get("user", {})
    return {
        "id": str(uid),
        "username": user.get("global_name") or user.get("username") or "Unknown User",
        "avatar": _avatar(uid, user.get("avatar")),
        "nickname": member.get("nick"),
        "roles": [str(x) for x in member.get("roles", [])],
    }


@mobile_api.get("/servers/<int:gid>/members")
@_token_user
def mobile_members(gid):
    if not _server_access(request.woods_user_id, gid):
        return jsonify(error="Permission denied."), 403
    rows = _discord("GET", f"/guilds/{gid}/members?limit=1000") or []
    members = [_discord_member_payload(gid, x) for x in rows if x.get("user")]
    members.sort(key=lambda x: x["username"].lower())
    return jsonify(members=members)


@mobile_api.post("/servers/<int:gid>/actions")
@_token_user
def mobile_server_action(gid):
    uid = int(request.woods_user_id)
    access = _server_access(uid, gid)
    if not access:
        return jsonify(error="Permission denied."), 403
    payload = request.get_json(silent=True) or {}
    action = str(payload.get("action", "")).strip().lower()
    now = datetime.now(timezone.utc)

    with SessionLocal() as db:
        premium = _premium_active(db, uid)

        if action == "role_create":
            name = str(payload.get("name", "")).strip()[:100]
            if not name:
                return jsonify(error="Role name is required."), 400
            body = {
                "name": name,
                "color": max(0, min(int(payload.get("color", 0) or 0), 0xFFFFFF)),
                "hoist": bool(payload.get("hoist", False)),
                "mentionable": bool(payload.get("mentionable", False)),
            }
            role = _discord("POST", f"/guilds/{gid}/roles", json=body)
            if not role:
                return jsonify(error="Discord could not create the role. Check Manage Roles permission."), 400
            _mobile_audit(db, gid, uid, "mobile_role_create", f"role={role.get('id')};name={name}")
            db.commit()
            return jsonify(status="ok", role=_roles(gid))

        if action in {"role_edit", "role_delete"}:
            rid = str(payload.get("role_id", "")).strip()
            if not rid.isdigit():
                return jsonify(error="A valid role is required."), 400
            if action == "role_delete":
                response = requests.delete(
                    DISCORD_API + f"/guilds/{gid}/roles/{rid}",
                    headers={"Authorization": f"Bot {DISCORD_TOKEN}"},
                    timeout=15,
                )
                if not response.ok:
                    return jsonify(error="Discord could not delete that role. The bot must be above it."), 400
                _mobile_audit(db, gid, uid, "mobile_role_delete", f"role={rid}")
            else:
                body = {}
                if "name" in payload: body["name"] = str(payload.get("name", "")).strip()[:100]
                if "color" in payload: body["color"] = max(0, min(int(payload.get("color", 0) or 0), 0xFFFFFF))
                if "hoist" in payload: body["hoist"] = bool(payload.get("hoist"))
                if "mentionable" in payload: body["mentionable"] = bool(payload.get("mentionable"))
                role = _discord("PATCH", f"/guilds/{gid}/roles/{rid}", json=body)
                if not role:
                    return jsonify(error="Discord could not update that role."), 400
                _mobile_audit(db, gid, uid, "mobile_role_edit", f"role={rid}")
            db.commit()
            return jsonify(status="ok", roles=_roles(gid))

        if action in {"role_assign", "role_remove"}:
            member_id = str(payload.get("user_id", "")).strip()
            role_id = str(payload.get("role_id", "")).strip()
            if not member_id.isdigit() or not role_id.isdigit():
                return jsonify(error="A valid member and role are required."), 400
            method = "put" if action == "role_assign" else "delete"
            response = requests.request(
                method,
                DISCORD_API + f"/guilds/{gid}/members/{member_id}/roles/{role_id}",
                headers={"Authorization": f"Bot {DISCORD_TOKEN}"},
                timeout=15,
            )
            if not response.ok:
                return jsonify(error="Discord could not change that member's role."), 400
            _mobile_audit(
                db, gid, uid,
                "mobile_role_assign" if action == "role_assign" else "mobile_role_remove",
                f"user={member_id};role={role_id}",
            )
            db.commit()
            return jsonify(status="ok")

        if action == "custom_command_save":
            if not premium:
                return jsonify(error="Custom Commands require Premium."), 403
            trigger = str(payload.get("trigger", "")).strip().lstrip("!").lower()[:100]
            response_text = str(payload.get("response", "")).strip()[:4000]
            command_id = payload.get("id")
            if not trigger or not response_text:
                return jsonify(error="Trigger and response are required."), 400
            row = db.get(CustomCommand, int(command_id)) if str(command_id or "").isdigit() else None
            if row and row.guild_id != gid:
                return jsonify(error="Command not found."), 404
            if not row:
                row = CustomCommand(guild_id=gid, created_by=uid, trigger=trigger, response=response_text, enabled=True)
                db.add(row)
            else:
                row.trigger = trigger; row.response = response_text; row.enabled = bool(payload.get("enabled", row.enabled))
            _mobile_audit(db, gid, uid, "mobile_custom_command_save", f"trigger={trigger}")
            db.commit()
            return jsonify(status="ok")

        if action == "custom_command_delete":
            if not premium:
                return jsonify(error="Custom Commands require Premium."), 403
            row = db.get(CustomCommand, int(payload.get("id", 0) or 0))
            if not row or row.guild_id != gid:
                return jsonify(error="Command not found."), 404
            db.delete(row); _mobile_audit(db, gid, uid, "mobile_custom_command_delete", f"id={row.id}"); db.commit()
            return jsonify(status="ok")

        if action == "custom_command_toggle":
            if not premium:
                return jsonify(error="Custom Commands require Premium."), 403
            row = db.get(CustomCommand, int(payload.get("id", 0) or 0))
            if not row or row.guild_id != gid:
                return jsonify(error="Command not found."), 404
            row.enabled = bool(payload.get("enabled", not row.enabled)); db.commit()
            return jsonify(status="ok")

        if action == "event_create":
            title = str(payload.get("title", "")).strip()[:200]
            description = str(payload.get("description", "")).strip()[:2000]
            try: minutes = int(payload.get("minutes", 0))
            except (TypeError, ValueError): minutes = 0
            if not title or not 1 <= minutes <= 525600:
                return jsonify(error="Enter a title and a duration from 1 minute to 365 days."), 400
            row = Event(guild_id=gid, title=title, description=description,
                        starts_at=now + timedelta(minutes=minutes),
                        channel_id=int(payload["channel_id"]) if str(payload.get("channel_id", "")).isdigit() else None)
            db.add(row); db.flush()
            _mobile_audit(db, gid, uid, "mobile_event_create", f"id={row.id};title={title}")
            db.commit()
            return jsonify(status="ok", id=row.id)

        if action == "event_delete":
            row = db.get(Event, int(payload.get("id", 0) or 0))
            if not row or row.guild_id != gid: return jsonify(error="Event not found."), 404
            db.delete(row); _mobile_audit(db, gid, uid, "mobile_event_delete", f"id={row.id}"); db.commit()
            return jsonify(status="ok")

        if action == "birthday_save":
            member_id = str(payload.get("user_id", "")).strip()
            try: month, day = int(payload.get("month")), int(payload.get("day"))
            except (TypeError, ValueError): return jsonify(error="Invalid birthday."), 400
            if not member_id.isdigit() or not 1 <= month <= 12 or not 1 <= day <= 31:
                return jsonify(error="Invalid birthday."), 400
            db.merge(Birthday(guild_id=gid, user_id=int(member_id), month=month, day=day))
            _mobile_audit(db, gid, uid, "mobile_birthday_save", f"user={member_id};date={month:02d}/{day:02d}"); db.commit()
            return jsonify(status="ok")

        if action == "birthday_delete":
            member_id = str(payload.get("user_id", "")).strip()
            row = db.get(Birthday, (gid, int(member_id))) if member_id.isdigit() else None
            if row: db.delete(row); _mobile_audit(db, gid, uid, "mobile_birthday_delete", f"user={member_id}"); db.commit()
            return jsonify(status="ok")

        if action == "suggestion_status":
            row = db.get(Suggestion, int(payload.get("id", 0) or 0))
            status = str(payload.get("status", "")).strip().lower()
            if not row or row.guild_id != gid or status not in {"pending", "approved", "rejected"}:
                return jsonify(error="Invalid suggestion or status."), 400
            row.status = status; _mobile_audit(db, gid, uid, "mobile_suggestion_status", f"id={row.id};status={status}"); db.commit()
            return jsonify(status="ok")

        if action == "poll_create":
            question = str(payload.get("question", "")).strip()[:200]
            options = [str(x).strip()[:100] for x in (payload.get("options") or []) if str(x).strip()][:10]
            channel_id = str(payload.get("channel_id", "")).strip()
            if not question or len(options) < 2 or not channel_id.isdigit():
                return jsonify(error="Question, at least two options and a channel are required."), 400
            embed = {"title": question, "description": "\n".join(f"{i+1}. {x}" for i, x in enumerate(options)),
                     "color": 0x38BDF8}
            message = _discord("POST", f"/channels/{channel_id}/messages", json={"embeds":[embed]})
            if not message:
                return jsonify(error="Discord could not post the poll."), 400
            db.add(__import__("database.models", fromlist=["Poll"]).Poll(
                guild_id=gid, channel_id=int(channel_id), message_id=int(message["id"]),
                question=question, options=options, votes={}
            ))
            _mobile_audit(db, gid, uid, "mobile_poll_create", f"channel={channel_id}")
            db.commit()
            return jsonify(status="ok")

        if action == "giveaway_create":
            prize = str(payload.get("prize", "")).strip()[:200]
            try: minutes, winners = int(payload.get("minutes", 0)), int(payload.get("winners", 1))
            except (TypeError, ValueError): minutes, winners = 0, 0
            channel_id = str(payload.get("channel_id", "")).strip()
            role_id = str(payload.get("required_role_id", "")).strip()
            custom = str(payload.get("message", "")).strip()[:1000]
            if not prize or not 1 <= minutes <= 10080 or not 1 <= winners <= 50 or not channel_id.isdigit():
                return jsonify(error="Prize, duration, winners and channel are required."), 400
            end = now + timedelta(minutes=minutes)
            embed = {"title":"🎁 GIVEAWAY","description":f"**{prize}**\n\nReact to enter!\nWinners: **{winners}**\nJoined: **0**\nEnds: <t:{int(end.timestamp())}:R>",
                     "color":0xD6AE65}
            if custom: embed["description"] += "\n\n" + custom
            message = _discord("POST", f"/channels/{channel_id}/messages", json={"embeds":[embed]})
            if not message: return jsonify(error="Discord could not post the giveaway."), 400
            row = Giveaway(guild_id=gid, channel_id=int(channel_id), message_id=int(message["id"]), prize=prize,
                           winners=winners, ends_at=end, status="running",
                           required_role_id=int(role_id) if role_id.isdigit() else None,
                           custom_message=custom or None)
            db.add(row); db.flush()
            # Attach the same persistent component used by GiveawayView so a
            # mobile-created giveaway is interactive immediately, not only
            # after the next bot restart.
            components = [{
                "type": 1,
                "components": [{
                    "type": 2,
                    "style": 3,
                    "label": "Join Giveaway",
                    "emoji": {"name": "🎉"},
                    "custom_id": f"woodsclub:giveaway:{row.id}:join"
                }]
            }]
            requests.patch(
                DISCORD_API + f"/channels/{channel_id}/messages/{message['id']}",
                headers={"Authorization": f"Bot {DISCORD_TOKEN}", "Content-Type": "application/json"},
                json={"components": components},
                timeout=15,
            )
            _mobile_audit(db, gid, uid, "mobile_giveaway_create", f"id={row.id};channel={channel_id}")
            db.commit()
            return jsonify(status="ok", id=row.id)

        if action == "poll_toggle":
            Poll = __import__("database.models", fromlist=["Poll"]).Poll
            row = db.get(Poll, int(payload.get("id", 0) or 0))
            if not row or row.guild_id != gid: return jsonify(error="Poll not found."), 404
            row.active = bool(payload.get("active", not row.active))
            _mobile_audit(db, gid, uid, "mobile_poll_toggle", f"id={row.id};active={row.active}")
            db.commit()
            return jsonify(status="ok")

        if action == "ticket_close":
            row = db.get(Ticket, int(payload.get("id", 0) or 0))
            if not row or row.guild_id != gid: return jsonify(error="Ticket not found."), 404
            row.status = "closed"; row.closed_at = now
            channel_id = int(row.channel_id)
            response = requests.delete(
                DISCORD_API + f"/channels/{channel_id}",
                headers={"Authorization": f"Bot {DISCORD_TOKEN}"},
                timeout=15,
            )
            if not response.ok and response.status_code != 404:
                return jsonify(error="Discord could not close the ticket channel."), 400
            _mobile_audit(db, gid, uid, "mobile_ticket_close", f"id={row.id}")
            db.commit()
            return jsonify(status="ok")

        if action == "giveaway_reroll":
            giveaway = db.get(Giveaway, int(payload.get("id", 0) or 0))
            if not giveaway or giveaway.guild_id != gid:
                return jsonify(error="Giveaway not found."), 404
            if giveaway.status != "ended":
                return jsonify(error="Only an ended giveaway can be rerolled."), 400

            entries = db.query(__import__("database.models", fromlist=["GiveawayEntry"]).GiveawayEntry).filter_by(
                giveaway_id=giveaway.id
            ).all()
            all_ids = [int(x.user_id) for x in entries]
            previous = {int(x) for x in (giveaway.winner_ids or [])}
            candidates = [uid_ for uid_ in all_ids if uid_ not in previous]

            role_id = int(giveaway.required_role_id) if giveaway.required_role_id else None
            if role_id:
                members = _discord("GET", f"/guilds/{gid}/members?limit=1000") or []
                eligible = {
                    int(m.get("user", {}).get("id"))
                    for m in members
                    if role_id in [int(x) for x in (m.get("roles") or []) if str(x).isdigit()]
                }
                candidates = [uid_ for uid_ in candidates if uid_ in eligible]

            if not candidates:
                return jsonify(error="There are no eligible participants available for a reroll."), 400

            selected = random.sample(candidates, min(int(giveaway.winners), len(candidates)))
            giveaway.winner_ids = selected
            db.commit()

            joined_count = len(all_ids)
            end = _utc(giveaway.ends_at) if giveaway.ends_at else datetime.now(timezone.utc)
            description = (
                f"**{giveaway.prize}**\n\n"
                f"Giveaway ended.\nWinners: **{giveaway.winners}**\n"
                f"Joined: **{joined_count}**\n"
                f"Ended: <t:{int(end.timestamp())}:R>"
            )
            if giveaway.custom_message:
                description += "\n\n" + str(giveaway.custom_message)
            embed = {"title":"🎁 GIVEAWAY — REROLLED","description":description,"color":0xD6AE65}
            message = _discord("PATCH", f"/channels/{int(giveaway.channel_id)}/messages/{int(giveaway.message_id)}",
                               json={"embeds":[embed],"components":[]})
            if not message:
                return jsonify(error="Winner was rerolled, but Discord could not update the giveaway message."), 502

            mentions = " ".join(f"<@{uid_}>" for uid_ in selected)
            _discord("POST", f"/channels/{int(giveaway.channel_id)}/messages", json={
                "content":f"🎊 **Giveaway reroll!** Congratulations {mentions}! You won **{giveaway.prize}**! 🎊",
                "allowed_mentions":{"parse":["users"]}
            })
            _mobile_audit(db,gid,uid,"mobile_giveaway_reroll",f"id={giveaway.id};winners={','.join(str(x) for x in selected)}")
            db.commit()
            return jsonify(status="ok", winners=selected, joined=joined_count)

        if action == "giveaway_end":
            row = db.get(Giveaway, int(payload.get("id", 0) or 0))
            if not row or row.guild_id != gid: return jsonify(error="Giveaway not found."), 404
            row.status = "ended"; db.commit()
            return jsonify(status="ok")

        return jsonify(error="Unknown server action."), 400



@mobile_api.post("/economy/action")
@_token_user
def economy_action():
    uid = int(request.woods_user_id)
    payload = request.get_json(silent=True) or {}
    action = str(payload.get("action", "")).strip().lower()
    try:
        amount = int(payload.get("amount", 0))
    except (TypeError, ValueError):
        amount = 0
    with SessionLocal() as db:
        a = db.get(EconomyAccount, uid)
        if not a:
            a = EconomyAccount(user_id=uid, balance=0, bank=0)
            db.add(a); db.flush()
        if action in {"deposit", "withdraw"}:
            if amount <= 0:
                return jsonify(error="Amount must be greater than 0."), 400
            if action == "deposit":
                if a.balance < amount: return jsonify(error="Not enough WC in your wallet."), 400
                a.balance -= amount; a.bank += amount; kind = "deposit"
            else:
                if a.bank < amount: return jsonify(error="Not enough WC in your bank."), 400
                a.bank -= amount; a.balance += amount; kind = "withdraw"
            db.add(BankTransaction(user_id=uid, transaction_type=kind, amount=amount, balance_after=a.bank))
            db.commit()
            return jsonify(status="ok", wallet=int(a.balance), bank=int(a.bank), network=int(a.balance + a.bank))
        if action == "buy":
            try:
                item_id = int(payload.get("item_id", 0))
            except (TypeError, ValueError):
                item_id = 0
            try:
                quantity = int(payload.get("quantity", 1) or 1)
            except (TypeError, ValueError):
                quantity = 1
            quantity = max(1, min(quantity, 100))

            item = db.get(ShopItem, item_id)
            if not item:
                return jsonify(error="Shop item not found."), 404
            if int(item.stock) == 0:
                return jsonify(error="That item is out of stock."), 400
            if int(item.stock) > 0 and quantity > int(item.stock):
                return jsonify(error="Not enough stock available."), 400

            price = int(item.price or 0)
            if price < 0:
                return jsonify(error="This shop item has an invalid price."), 400
            total = price * quantity
            if a.balance < total:
                return jsonify(error="Not enough wallet WC."), 400

            try:
                a.balance -= total
                inv = db.query(InventoryItem).filter_by(
                    user_id=uid, item_id=item.id
                ).first()
                if inv:
                    inv.quantity = int(inv.quantity or 0) + quantity
                else:
                    db.add(InventoryItem(
                        user_id=uid,
                        item_id=item.id,
                        quantity=quantity,
                    ))
                if int(item.stock) > 0:
                    item.stock -= quantity

                # Purchase data is the primary transaction. Keep the optional
                # mobile audit entry from making a valid shop purchase fail.
                db.commit()
            except Exception:
                db.rollback()
                return jsonify(error="Purchase could not be completed. Please try again."), 500

            try:
                _mobile_audit(
                    db, None, uid, "mobile_shop_purchase",
                    f"item={item.id};quantity={quantity};total={total}"
                )
                db.commit()
            except Exception:
                db.rollback()

            return jsonify(
                status="ok",
                wallet=int(a.balance),
                bank=int(a.bank),
                network=int(a.balance + a.bank),
            )
    return jsonify(error="Unknown economy action."), 400


@mobile_api.get("/notifications")
@_token_user
def notifications():
    uid=request.woods_user_id
    try: limit=min(max(int(request.args.get("limit",50)),1),100)
    except (TypeError,ValueError): limit=50
    with SessionLocal() as db:
        premium=_premium_active(db,uid); audience="premium" if premium else "free"
        rows=db.query(AppNotification).filter(
            (AppNotification.audience=="all")|(AppNotification.audience==audience)|(AppNotification.audience==f"user:{uid}")
        ).order_by(AppNotification.created_at.desc()).limit(limit).all()
        read_ids={int(x[0]) for x in db.query(AppNotificationRead.notification_id).filter(
            AppNotificationRead.user_id==uid,AppNotificationRead.notification_id.in_([r.id for r in rows] or [-1])
        ).all()}
        return jsonify(notifications=[{"id":r.id,"title":r.title,"message":r.message,"category":r.category,
                                       "action_url":r.action_url,"created_at":_utc(r.created_at).isoformat(),"read":r.id in read_ids} for r in rows],
                       unread_count=sum(1 for r in rows if r.id not in read_ids))


@mobile_api.post("/notifications/<int:notification_id>/read")
@_token_user
def notification_read(notification_id):
    uid=request.woods_user_id
    with SessionLocal() as db:
        row=db.get(AppNotification,notification_id)
        if not row:return jsonify(error="Notification not found."),404
        if not db.query(AppNotificationRead).filter_by(notification_id=notification_id,user_id=uid).first():
            db.add(AppNotificationRead(notification_id=notification_id,user_id=uid));db.commit()
    return jsonify(status="ok")


@mobile_api.post("/notifications/read-all")
@_token_user
def notifications_read_all():
    uid=request.woods_user_id
    with SessionLocal() as db:
        premium=_premium_active(db,uid);audience="premium" if premium else "free"
        rows=db.query(AppNotification.id).filter(
            (AppNotification.audience=="all")|(AppNotification.audience==audience)|(AppNotification.audience==f"user:{uid}")
        ).all()
        existing={int(x[0]) for x in db.query(AppNotificationRead.notification_id).filter_by(user_id=uid).all()}
        for (nid,) in rows:
            if int(nid) not in existing: db.add(AppNotificationRead(notification_id=nid,user_id=uid))
        db.commit()
    return jsonify(status="ok")


@mobile_api.post("/device")
@_token_user
def register_device():
    payload=request.get_json(silent=True) or {}; token=str(payload.get("fcm_token","")).strip()
    if not token:return jsonify(error="Missing FCM token."),400
    uid=request.woods_user_id; platform=str(payload.get("platform","android")).strip()[:20] or "android"
    version=str(payload.get("app_version","1.0.0")).strip()[:40] or "1.0.0"; now=datetime.now(timezone.utc)
    with SessionLocal() as db:
        row=db.query(MobileDevice).filter_by(fcm_token=token).first()
        if row: row.user_id=uid;row.platform=platform;row.app_version=version;row.active=True;row.last_seen_at=now
        else: db.add(MobileDevice(user_id=uid,fcm_token=token,platform=platform,app_version=version,active=True,last_seen_at=now))
        db.commit()
    return jsonify(status="ok")


@mobile_api.post("/auth/logout")
@_token_user
def logout():
    header=request.headers.get("Authorization","");raw=header.split(" ",1)[1].strip()
    with SessionLocal() as db:
        db.query(MobileSession).filter_by(token_hash=_hash(raw)).delete();db.commit()
    return jsonify(status="ok")
