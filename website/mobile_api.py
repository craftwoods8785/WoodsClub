import hashlib
import secrets
from datetime import datetime, timezone, timedelta
from functools import wraps
from urllib.parse import urlencode

import requests
from flask import Blueprint, jsonify, redirect, request

from shared.config import (
    DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET, MOBILE_REDIRECT_URI, WEB_URL,
)
from database.core import SessionLocal
from database.models import (
    AppNotification, AppNotificationRead, EconomyAccount, MobileAuthCode,
    MobileDevice, MobileSession, PlayerProgress, PremiumUser, User,
)
from website.notifications import _premium_active

mobile_api = Blueprint("mobile_api", __name__, url_prefix="/api/v1/mobile")
DISCORD_API = "https://discord.com/api/v10"
APP_SCHEME = "woodsclub://auth"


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


@mobile_api.get("/auth/start")
def auth_start():
    if not DISCORD_CLIENT_ID or not DISCORD_CLIENT_SECRET:
        return jsonify(error="Discord OAuth is not configured."), 503
    state = secrets.token_urlsafe(32)
    with SessionLocal() as db:
        db.add(MobileAuthCode(
            code_hash=_hash(state), user_id=0,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        ))
        db.commit()
    params = {
        "client_id": DISCORD_CLIENT_ID,
        "redirect_uri": MOBILE_REDIRECT_URI,
        "response_type": "code",
        "scope": "identify guilds",
        "state": state,
    }
    return jsonify(authorization_url="https://discord.com/oauth2/authorize?" + urlencode(params))


@mobile_api.get("/auth/callback")
def auth_callback():
    state = request.args.get("state", "")
    code = request.args.get("code", "")
    if not state or not code:
        return "WoodsClub mobile sign-in was cancelled or incomplete.", 400

    with SessionLocal() as db:
        state_row = db.query(MobileAuthCode).filter_by(
            code_hash=_hash(state), user_id=0, used=False
        ).first()
        if not state_row or _utc(state_row.expires_at) <= datetime.now(timezone.utc):
            return "Invalid or expired mobile sign-in request.", 400
        state_row.used = True
        db.commit()

    token = requests.post("https://discord.com/api/oauth2/token", data={
        "client_id": DISCORD_CLIENT_ID,
        "client_secret": DISCORD_CLIENT_SECRET,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": MOBILE_REDIRECT_URI,
    }, timeout=15)
    if not token.ok:
        return "Discord sign-in could not be completed.", 502

    access = token.json().get("access_token")
    if not access:
        return "Discord did not return an access token.", 502

    headers = {"Authorization": f"Bearer {access}"}
    me = requests.get(DISCORD_API + "/users/@me", headers=headers, timeout=15)
    if not me.ok:
        return "Discord account information could not be loaded.", 502

    user = me.json()
    uid = int(user["id"])
    display_name = user.get("global_name") or user.get("username") or "Woods Member"

    with SessionLocal() as db:
        row = db.get(User, uid)
        if row:
            row.username = display_name
            row.discord_username = user.get("username")
            row.avatar = user.get("avatar")
            row.profile_fetched_at = datetime.now(timezone.utc)
        else:
            db.add(User(
                id=uid,
                username=display_name,
                discord_username=user.get("username"),
                avatar=user.get("avatar"),
                profile_fetched_at=datetime.now(timezone.utc),
            ))
        if not db.get(EconomyAccount, uid):
            db.add(EconomyAccount(user_id=uid, balance=0, bank=0))
        db.commit()

        one_time = secrets.token_urlsafe(48)
        db.add(MobileAuthCode(
            code_hash=_hash(one_time), user_id=uid,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=2),
        ))
        db.commit()

    return redirect(APP_SCHEME + "?code=" + one_time)


@mobile_api.post("/auth/exchange")
def auth_exchange():
    payload = request.get_json(silent=True) or {}
    code = str(payload.get("code", "")).strip()
    if not code:
        return jsonify(error="Missing sign-in code."), 400

    with SessionLocal() as db:
        row = db.query(MobileAuthCode).filter_by(
            code_hash=_hash(code), used=False
        ).first()
        if not row or row.user_id == 0 or _utc(row.expires_at) <= datetime.now(timezone.utc):
            return jsonify(error="Invalid or expired sign-in code."), 401
        uid = int(row.user_id)
        row.used = True
        raw_token = secrets.token_urlsafe(64)
        db.add(MobileSession(
            token_hash=_hash(raw_token), user_id=uid,
            expires_at=datetime.now(timezone.utc) + timedelta(days=60),
        ))
        user = db.get(User, uid)
        premium = _premium_active(db, uid)
        db.commit()

    return jsonify(
        token=raw_token,
        expires_in=60 * 24 * 60 * 60,
        user={
            "username": user.username if user else "Woods Member",
            "discord_username": user.discord_username if user else None,
            "avatar": (
                f"https://cdn.discordapp.com/avatars/{uid}/{user.avatar}.{'gif' if str(user.avatar).startswith('a_') else 'png'}?size=256"
                if user and user.avatar else None
            ),
        },
        premium=premium,
    )


@mobile_api.get("/me")
@_token_user
def mobile_me():
    uid = request.woods_user_id
    with SessionLocal() as db:
        user = db.get(User, uid)
        account = db.get(EconomyAccount, uid)
        progress = db.get(PlayerProgress, uid)
        premium = db.get(PremiumUser, uid)

        expires = None
        if premium and premium.expires_at:
            expires = _utc(premium.expires_at).isoformat()

    return jsonify(
        user={
            "username": user.username if user else "Woods Member",
            "discord_username": user.discord_username if user else None,
            "avatar": (
                f"https://cdn.discordapp.com/avatars/{uid}/{user.avatar}.{'gif' if str(user.avatar).startswith('a_') else 'png'}?size=256"
                if user and user.avatar else None
            ),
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
        premium={
            "active": _premium_active(db, uid),
            "expires_at": expires,
        },
    )


@mobile_api.get("/notifications")
@_token_user
def notifications():
    uid = request.woods_user_id
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 100)
    except (TypeError, ValueError):
        limit = 50

    with SessionLocal() as db:
        premium = _premium_active(db, uid)
        audience = "premium" if premium else "free"
        rows = db.query(AppNotification).filter(
            (AppNotification.audience == "all") |
            (AppNotification.audience == audience) |
            (AppNotification.audience == f"user:{uid}")
        ).order_by(AppNotification.created_at.desc()).limit(limit).all()

        read_ids = {
            int(x[0]) for x in db.query(AppNotificationRead.notification_id).filter(
                AppNotificationRead.user_id == uid,
                AppNotificationRead.notification_id.in_([r.id for r in rows] or [-1]),
            ).all()
        }

        return jsonify(
            notifications=[{
                "id": row.id,
                "title": row.title,
                "message": row.message,
                "category": row.category,
                "action_url": row.action_url,
                "created_at": _utc(row.created_at).isoformat(),
                "read": row.id in read_ids,
            } for row in rows],
            unread_count=sum(1 for row in rows if row.id not in read_ids),
        )


@mobile_api.post("/notifications/<int:notification_id>/read")
@_token_user
def notification_read(notification_id):
    uid = request.woods_user_id
    with SessionLocal() as db:
        row = db.get(AppNotification, notification_id)
        if not row:
            return jsonify(error="Notification not found."), 404
        db_row = db.query(AppNotificationRead).filter_by(
            notification_id=notification_id, user_id=uid
        ).first()
        if not db_row:
            db.add(AppNotificationRead(notification_id=notification_id, user_id=uid))
            db.commit()
    return jsonify(status="ok")


@mobile_api.post("/notifications/read-all")
@_token_user
def notifications_read_all():
    uid = request.woods_user_id
    with SessionLocal() as db:
        premium = _premium_active(db, uid)
        audience = "premium" if premium else "free"
        rows = db.query(AppNotification.id).filter(
            (AppNotification.audience == "all") |
            (AppNotification.audience == audience) |
            (AppNotification.audience == f"user:{uid}")
        ).all()
        existing = {
            int(x[0]) for x in db.query(AppNotificationRead.notification_id).filter(
                AppNotificationRead.user_id == uid
            ).all()
        }
        for (nid,) in rows:
            if int(nid) not in existing:
                db.add(AppNotificationRead(notification_id=nid, user_id=uid))
        db.commit()
    return jsonify(status="ok")


@mobile_api.post("/device")
@_token_user
def register_device():
    payload = request.get_json(silent=True) or {}
    token = str(payload.get("fcm_token", "")).strip()
    if not token:
        return jsonify(error="FCM token is required."), 400
    platform = str(payload.get("platform", "android")).strip()[:20] or "android"
    version = str(payload.get("app_version", "1.0.0")).strip()[:40] or "1.0.0"

    with SessionLocal() as db:
        row = db.query(MobileDevice).filter_by(fcm_token=token).first()
        if row:
            row.user_id = request.woods_user_id
            row.platform = platform
            row.app_version = version
            row.active = True
            row.last_seen_at = datetime.now(timezone.utc)
        else:
            db.add(MobileDevice(
                user_id=request.woods_user_id, fcm_token=token,
                platform=platform, app_version=version,
            ))
        db.commit()
    return jsonify(status="registered")


@mobile_api.delete("/device")
@_token_user
def unregister_device():
    payload = request.get_json(silent=True) or {}
    token = str(payload.get("fcm_token", "")).strip()
    with SessionLocal() as db:
        row = db.query(MobileDevice).filter_by(
            user_id=request.woods_user_id, fcm_token=token
        ).first()
        if row:
            row.active = False
            db.commit()
    return jsonify(status="ok")


@mobile_api.post("/auth/logout")
@_token_user
def logout():
    header = request.headers.get("Authorization", "")
    raw = header.split(" ", 1)[1].strip()
    with SessionLocal() as db:
        db.query(MobileSession).filter_by(token_hash=_hash(raw)).delete()
        db.commit()
    return jsonify(status="ok")
