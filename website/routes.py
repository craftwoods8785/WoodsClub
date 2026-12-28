from functools import wraps
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode
import secrets
import logging
import hashlib
import time
import re
import requests
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from flask import Blueprint, render_template, redirect, url_for, session, request, abort, jsonify, flash
from shared.config import *
from shared.branding import BRAND, TAGLINE, FOOTER
from shared.features import FEATURES
from database.core import SessionLocal
from database.models import *
from .notifications import create_notification

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("discord_user"):
            return redirect(url_for("main.login"))
        return view(*args, **kwargs)
    return wrapped


bp = Blueprint("main", __name__)

@bp.get("/privacy")
def privacy_policy():
    """Public privacy policy for the WoodsClub website and Android app."""
    return render_template("privacy.html")


@bp.get("/terms")
def terms_of_service():
    """Public Terms of Service for WoodsClub."""
    return render_template("terms.html")


log = logging.getLogger("woodsclub.website")
DISCORD_API = "https://discord.com/api/v10"


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def current_user():
    user = session.get("discord_user")
    if not user:
        return None
    # Discord guild lists can exceed the browser's cookie limit. Keep only
    # identity data in the signed session and load guilds from PostgreSQL.
    if "guilds" not in user:
        user = dict(user)
        try:
            with SessionLocal() as db:
                link = db.get(WebsiteDiscordLink, int(user["id"]))
                user["guilds"] = (link.guilds or []) if link else []
        except Exception:
            log.exception("Could not load linked Discord guilds")
            user["guilds"] = []
    return user

def logged_in(): return current_user() is not None

def require_login():
    if not logged_in(): return redirect(url_for("main.login"))
    return None


def manageable(g):
    try: perms = int(g.get("permissions", "0"))
    except (TypeError, ValueError): perms = 0
    return bool(g.get("owner")) or bool(perms & 0x8) or bool(perms & 0x20) or bool(perms & 0x2000)


def user_guild(gid):
    u = current_user()
    if not u: return None
    return next((g for g in u.get("guilds", []) if int(g["id"]) == int(gid) and (manageable(g) or int(u["id"]) == OWNER_ID)), None)


def icon_url(g):
    if g and g.get("icon"):
        return f"https://cdn.discordapp.com/icons/{g['id']}/{g['icon']}.png?size=256"
    return None


def avatar_url(user_id, avatar=None):
    """
    Return the current Discord CDN avatar URL for a user.

    Discord animated avatars use GIFs; normal avatars use PNGs. If the
    account has no custom avatar, use Discord's deterministic default avatar.
    """
    if avatar:
        extension = "gif" if str(avatar).startswith("a_") else "png"
        return f"https://cdn.discordapp.com/avatars/{int(user_id)}/{avatar}.{extension}?size=128"

    default_index = (int(user_id) >> 22) % 6
    return f"https://cdn.discordapp.com/embed/avatars/{default_index}.png?size=128"


_discord_get_cache = {}


def bot_request(path, method="GET", **kwargs):
    if not DISCORD_TOKEN: return None, "Discord bot token is not configured."
    cache_key = None
    now = time.monotonic()
    if method.upper() == "GET" and not kwargs:
        cache_key = path
        cached = _discord_get_cache.get(cache_key)
        if cached and cached[0] > now:
            return cached[1], None
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bot {DISCORD_TOKEN}"
    headers.setdefault("User-Agent", "WoodsClub/1.0")
    try:
        r = requests.request(method, DISCORD_API + path, headers=headers, timeout=8, **kwargs)
        if r.status_code >= 400: return None, f"Discord API returned {r.status_code}."
        data = r.json() if r.content else {}
        if cache_key is not None:
            _discord_get_cache[cache_key] = (now + 30.0, data)
            if len(_discord_get_cache) > 500:
                for key, value in list(_discord_get_cache.items()):
                    if value[0] <= now:
                        _discord_get_cache.pop(key, None)
        return data, None
    except requests.RequestException as exc:
        return None, str(exc)


def guild_channels(gid):
    data, err = bot_request(f"/guilds/{gid}/channels")
    if err: return [], err
    return [x for x in data if x.get("type") in (0, 4, 5, 10, 11, 12, 13)], None


def guild_roles(gid):
    data, err = bot_request(f"/guilds/{gid}/roles")
    return (data or []), err


def guild_live(gid):
    data, err = bot_request(f"/guilds/{gid}?with_counts=true")
    return data, err





def sync_native_automod(gid, form):
    """Create/update only WoodsClub-owned native Discord AutoMod rules."""
    existing, err = bot_request(f"/guilds/{gid}/auto-moderation/rules")
    if err:
        return False, f"Could not read Discord AutoMod rules: {err}"
    existing = existing if isinstance(existing, list) else []
    managed = {str(rule.get("name")): rule for rule in existing
               if str(rule.get("name", "")).startswith("WoodsClub • ")}
    keywords = [x.strip()[:60] for x in re.split(r"[,\n]", form.get("keywords", "")) if x.strip()]
    keywords = list(dict.fromkeys(keywords))[:100]
    try:
        mention_limit = max(1, min(50, int(form.get("mention_limit", "5"))))
    except (TypeError, ValueError):
        mention_limit = 5

    desired = {}
    if "native_spam" in form:
        desired["WoodsClub • Spam protection"] = {
            "name": "WoodsClub • Spam protection", "event_type": 1,
            "trigger_type": 3, "trigger_metadata": {},
            "actions": [{"type": 1}], "enabled": True,
            "exempt_roles": [], "exempt_channels": [],
        }
    if "native_links" in form:
        desired["WoodsClub • Link protection"] = {
            "name": "WoodsClub • Link protection", "event_type": 1,
            "trigger_type": 1,
            "trigger_metadata": {"regex_patterns": [r"https?://\S+|discord\.gg/\S+"]},
            "actions": [{"type": 1}], "enabled": True,
            "exempt_roles": [], "exempt_channels": [],
        }
    if "native_keywords" in form and keywords:
        desired["WoodsClub • Keyword filter"] = {
            "name": "WoodsClub • Keyword filter", "event_type": 1,
            "trigger_type": 1, "trigger_metadata": {"keyword_filter": keywords},
            "actions": [{"type": 1}], "enabled": True,
            "exempt_roles": [], "exempt_channels": [],
        }
    if "native_mentions" in form:
        desired["WoodsClub • Mention limit"] = {
            "name": "WoodsClub • Mention limit", "event_type": 1,
            "trigger_type": 5,
            "trigger_metadata": {"mention_total_limit": mention_limit, "mention_raid_protection_enabled": True},
            "actions": [{"type": 1}], "enabled": True,
            "exempt_roles": [], "exempt_channels": [],
        }

    if "disable_all" in form:
        desired.clear()

    for name, payload in desired.items():
        old = managed.pop(name, None)
        if old:
            _, err = bot_request(
                f"/guilds/{gid}/auto-moderation/rules/{old['id']}",
                method="PUT", json=payload,
            )
        else:
            _, err = bot_request(f"/guilds/{gid}/auto-moderation/rules", method="POST", json=payload)
        if err:
            return False, f"Discord could not save '{name}': {err}"

    for old in managed.values():
        _, err = bot_request(
            f"/guilds/{gid}/auto-moderation/rules/{old['id']}", method="DELETE"
        )
        if err:
            return False, f"Discord could not remove '{old.get('name', 'a WoodsClub rule')}': {err}"
    _discord_get_cache.pop(f"/guilds/{gid}/auto-moderation/rules", None)
    return True, None


def is_premium(uid):
    with SessionLocal() as db:
        row = db.get(PremiumUser, int(uid))

        if not row or not row.expires_at:
            return False

        expires_at = row.expires_at

        # SQLite/PostgreSQL can return either naive or timezone-aware datetimes.
        # Normalize to UTC before comparing.
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        else:
            expires_at = expires_at.astimezone(timezone.utc)

        return expires_at > datetime.now(timezone.utc)


def ensure_account(uid):
    with SessionLocal() as db:
        row = db.get(EconomyAccount, int(uid))
        if not row:
            row = EconomyAccount(user_id=int(uid), balance=0, bank=0)
            db.add(row); db.commit()
        return row.balance, row.bank


def audit(gid, actor, action, details=""):
    with SessionLocal() as db:
        db.add(AuditLog(guild_id=gid, actor_id=actor, action=action, details=details)); db.commit()


SEASON_THEMES = {
    "spring": {"label": "Spring", "emoji": "🌸", "primary": "#F4A7BB", "secondary": "#A8DDB5", "accent": "#C7B5EA", "background": "#14231D", "cards": "#203329", "text": "#FFF0D9"},
    "summer": {"label": "Summer", "emoji": "☀️", "primary": "#FFD166", "secondary": "#7ED6DF", "accent": "#FF8C69", "background": "#101827", "cards": "#1C293B", "text": "#F4F7FB"},
    "autumn": {"label": "Autumn", "emoji": "🍂", "primary": "#C65D32", "secondary": "#D69E36", "accent": "#A34343", "background": "#211812", "cards": "#302219", "text": "#F3E5C8"},
    "winter": {"label": "Winter", "emoji": "❄️", "primary": "#DCEEFF", "secondary": "#FFFFFF", "accent": "#AAB7C4", "background": "#101B2A", "cards": "#1B293A", "text": "#F4F7FB"},
    "auto": {"label": "Automatic (Calendar)", "emoji": "🗓️", "primary": "#D6B56D", "secondary": "#71C9F5", "accent": "#9478FF", "background": "#080D18", "cards": "#101A2C", "text": "#F4F5FA"},
    "default": {"label": "Other (Default)", "emoji": "👑", "primary": "#D4AF37", "secondary": "#00D9FF", "accent": "#8B5CF6", "background": "#111111", "cards": "#252525", "text": "#E5E5E5"},
}


def get_global_theme():
    """Read the persisted global theme on each request so every worker/device sees updates immediately."""
    try:
        with SessionLocal() as db:
            row = db.get(SiteSetting, "seasonal_theme")
            value = row.value if row and row.value else "default"
            return value if value in SEASON_THEMES else "default"
    except Exception:
        log.exception("Could not read global seasonal theme")
        return "default"


def base_context(**extra):
    u = current_user()
    return dict(brand=BRAND, tagline=TAGLINE, footer=FOOTER, user=u, csrf=csrf_token(),
                premium=is_premium(u["id"]) if u else False,
                owner=bool(u and int(u["id"]) == OWNER_ID), **extra)


@bp.app_context_processor
def inject():
    custom = {}
    try:
        with SessionLocal() as db:
            keys = ["marketplace_logo_url", "marketplace_favicon_url", "theme_bg",
                    "theme_panel", "theme_accent", "theme_accent2", "theme_text", "theme_muted",
                    "season_effects_enabled", "season_effects_intensity"]
            custom = {row.key: row.value for row in db.query(SiteSetting).filter(SiteSetting.key.in_(keys)).all()}
    except Exception:
        log.exception("Could not load global website branding settings")
    return {
        "brand": BRAND, "csrf": csrf_token(), "features": FEATURES,
        "season_theme": get_global_theme(), "season_themes": SEASON_THEMES,
        "season_effects_enabled": str(custom.get("season_effects_enabled", "1")).strip().lower() in {"1", "true", "on", "yes", "enabled"},
        "season_effects_intensity": custom.get("season_effects_intensity", "2"),
        "wc_brand_logo": custom.get("marketplace_logo_url", ""),
        "wc_brand_favicon": custom.get("marketplace_favicon_url", ""),
        "wc_theme": {
            "bg": custom.get("theme_bg", "#05050a"),
            "panel": custom.get("theme_panel", "#0f0f19"),
            "accent": custom.get("theme_accent", "#8b5cf6"),
            "accent2": custom.get("theme_accent2", "#38bdf8"),
            "text": custom.get("theme_text", "#f6f3ff"),
            "muted": custom.get("theme_muted", "#9b97aa"),
        },
    }


@bp.get("/")
def home():
    if session.get("website_account_id"):
        return redirect(url_for("marketplace.portal"))
    with SessionLocal() as db:
        invite_setting = db.get(SiteSetting, "marketplace_discord_invite")
        announcement_setting = db.get(SiteSetting, "marketplace_announcement")
        discord_invite = invite_setting.value if invite_setting and invite_setting.value else "https://discord.gg/mXhtdxzkJ8"
        announcement = announcement_setting.value if announcement_setting else ""
    return render_template(
        "home.html", **base_context(),
        discord_invite=discord_invite, announcement=announcement,
    )


@bp.get("/health")
def health():
    try:
        with SessionLocal() as db:
            db.execute(__import__("sqlalchemy").text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    # Only report configuration presence; never expose the secret itself.
    ai_configured = bool(GROQ_API_KEY)
    return jsonify(
        status="ok" if db_ok else "degraded",
        database=db_ok,
        friday_ai={"configured": ai_configured, "model": GROQ_MODEL if ai_configured else None},
        brand=BRAND,
    )


@bp.get("/auth/login")
def login():
    if session.get("website_account_id"):
        return redirect(url_for("marketplace.portal"))
    from flask import make_response
    response = make_response(render_template("login.html", **base_context(next=request.args.get("next", ""))))
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response

@bp.get("/auth/register")
def register():
    if session.get("website_account_id"):
        return redirect(url_for("marketplace.portal"))
    from flask import make_response
    response = make_response(render_template("register.html", **base_context(next=request.args.get("next", ""))))
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response

@bp.get("/auth/discord")
def discord_login():
    if not DISCORD_CLIENT_ID or not DISCORD_CLIENT_SECRET:
        return "Discord OAuth is not configured. Add DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET to .env.", 503
    # A signed, time-limited state token avoids relying on browser cookies
    # surviving Discord's external-app / browser redirect on mobile.
    serializer = URLSafeTimedSerializer(DISCORD_CLIENT_SECRET, salt="woodsclub-discord-oauth-v2")
    state = serializer.dumps({"flow": "login", "nonce": secrets.token_urlsafe(32)})
    key_fp = hashlib.sha256(DISCORD_CLIENT_SECRET.encode("utf-8")).hexdigest()[:12]
    log.info("Discord OAuth state issued: deployment=%s key_fp=%s state_len=%s",
             os.getenv("VERCEL_GIT_COMMIT_SHA", "unknown"), key_fp, len(state))
    params = {
        "client_id": DISCORD_CLIENT_ID,
        "redirect_uri": DISCORD_REDIRECT_URI,
        "response_type": "code",
        "scope": "identify guilds",
        "state": state,
    }
    return redirect("https://discord.com/oauth2/authorize?" + urlencode(params))


@bp.get("/auth/callback")
def callback():
    returned_state = request.args.get("state", "")
    serializer = URLSafeTimedSerializer(DISCORD_CLIENT_SECRET, salt="woodsclub-discord-oauth-v2")
    key_fp = hashlib.sha256(DISCORD_CLIENT_SECRET.encode("utf-8")).hexdigest()[:12]
    log.info("Discord OAuth callback received: deployment=%s key_fp=%s state_present=%s state_len=%s",
             os.getenv("VERCEL_GIT_COMMIT_SHA", "unknown"), key_fp, bool(returned_state), len(returned_state))
    try:
        payload = serializer.loads(returned_state, max_age=600)
        if not isinstance(payload, dict) or not payload.get("nonce"):
            raise BadSignature("Invalid OAuth state payload")
    except SignatureExpired:
        log.warning("Discord OAuth state expired: deployment=%s key_fp=%s",
                    os.getenv("VERCEL_GIT_COMMIT_SHA", "unknown"), key_fp)
        abort(400, "Discord login expired. Please start a new login.")
    except BadSignature:
        log.warning("Discord OAuth state signature mismatch: deployment=%s key_fp=%s state_len=%s",
                    os.getenv("VERCEL_GIT_COMMIT_SHA", "unknown"), key_fp, len(returned_state))
        abort(400, "OAuth state verification failed. Please restart Discord login.")
    session.pop("oauth_state", None)
    code = request.args.get("code")
    if not code: abort(400, "Missing OAuth code")
    token = requests.post("https://discord.com/api/oauth2/token", data={
        "client_id": DISCORD_CLIENT_ID, "client_secret": DISCORD_CLIENT_SECRET,
        "grant_type": "authorization_code", "code": code, "redirect_uri": DISCORD_REDIRECT_URI
    }, timeout=15)
    if not token.ok: return f"Discord OAuth failed ({token.status_code}). Check the redirect URL and client credentials.", 502
    access = token.json().get("access_token")
    headers = {"Authorization": f"Bearer {access}"}
    me = requests.get(DISCORD_API + "/users/@me", headers=headers, timeout=15)
    gs = requests.get(DISCORD_API + "/users/@me/guilds", headers=headers, timeout=15)
    if not me.ok or not gs.ok: return "Discord account information could not be loaded.", 502
    user, guilds = me.json(), gs.json()
    uid = int(user["id"]); username = user["username"]; display_name = user.get("global_name") or username
    profile_fetched_at = datetime.now(timezone.utc)
    session["discord_user"] = {"id": uid, "username": display_name, "avatar": user.get("avatar")}
    with SessionLocal() as db:
        row = db.get(User, uid)
        if row:
            row.username = display_name
            row.discord_username = username
            row.avatar = user.get("avatar")
            row.profile_fetched_at = profile_fetched_at
        else:
            db.add(User(
                id=uid,
                username=display_name,
                discord_username=username,
                avatar=user.get("avatar"),
                profile_fetched_at=profile_fetched_at,
            ))
        db.commit()
    ensure_account(uid)

    # Discord linking and dashboard login share one registered callback.
    # Signed state keeps the flow independent of browser session cookies.
    if payload.get("flow") == "link":
        try:
            account_id = int(payload.get("account_id", 0))
        except (TypeError, ValueError):
            abort(400, "Invalid Discord link request.")
        if account_id <= 0:
            abort(400, "Invalid Discord link request.")
        with SessionLocal() as db:
            account = db.get(WebsiteAccount, account_id)
            if not account or not account.is_active:
                abort(401, "The WoodsClub account for this Discord link no longer exists.")
            by_discord = db.get(WebsiteDiscordLink, uid)
            by_account = db.query(WebsiteDiscordLink).filter_by(account_id=account_id).first()
            if by_discord and int(by_discord.account_id) != account_id:
                abort(409, "That Discord account is already linked to another WoodsClub account.")
            if by_account and int(by_account.discord_user_id) != uid:
                abort(409, "Unlink the currently connected Discord account before linking another one.")
            link = by_discord or WebsiteDiscordLink(
                discord_user_id=uid, account_id=account_id,
                discord_username=username, display_name=display_name,
                avatar=user.get("avatar"), guilds=guilds,
            )
            link.account_id = account_id
            link.discord_username = username
            link.display_name = display_name
            link.avatar = user.get("avatar")
            link.guilds = guilds
            link.linked_at = datetime.now(timezone.utc)
            db.add(link)
            db.commit()
        session["website_account_id"] = account_id
        flash("Discord connected. Your account is verified for WoodsClub orders.", "success")
        next_url = payload.get("next")
        if isinstance(next_url, str) and next_url.startswith("/") and not next_url.startswith("//"):
            return redirect(next_url)
        return redirect(url_for("main.dashboard"))

    # Return to the protected page that initiated Discord OAuth, if any.
    next_url = session.pop("oauth_next", None)
    if isinstance(next_url, str) and next_url.startswith("/") and not next_url.startswith("//"):
        response = redirect(next_url)
    else:
        response = redirect(url_for("main.dashboard"))
    return response


@bp.get("/logout")
def logout():
    session.clear(); return redirect(url_for("main.home"))


@bp.get("/dashboard")
def dashboard():
    r = require_login()
    if r: return r
    u = current_user(); gs = []
    for g in u.get("guilds", []):
        if manageable(g):
            live, _ = guild_live(g["id"])
            merged = dict(g); merged["icon_url"] = icon_url(g)
            merged["member_count"] = (live or {}).get("approximate_member_count") or (live or {}).get("member_count")
            merged["bot_present"] = bool(live)
            gs.append(merged)
    balance, bank = ensure_account(u["id"])
    with SessionLocal() as db:
        acct = db.get(EconomyAccount, u["id"])
        rank = None
        if acct:
            rank = db.query(EconomyAccount).filter(
                (EconomyAccount.balance + EconomyAccount.bank) > (acct.balance + acct.bank)
            ).count() + 1
        level = db.query(LevelProfile).filter_by(user_id=u["id"]).order_by(LevelProfile.level.desc()).first()
        shop_count = db.query(ShopItem).count()
        premium_row = db.get(PremiumUser, u["id"])
    return render_template("dashboard.html", **base_context(guilds=gs, balance=balance, bank=bank,
        rank=rank, level=level.level if level else 0, shop_count=shop_count, premium_row=premium_row))


@bp.get("/leaderboard")
def global_leaderboard():
    r = require_login()
    if r: return r

    # EconomyAccount.user_id remains an internal database key only.
    # Discord identity data is cached in users so a global leaderboard does not
    # make a Discord API request for every row on every page load.
    with SessionLocal() as db:
        # Global economy leaderboard is ranked by the user's total network wealth:
        # Wallet + Bank. Keep the individual balances available for display.
        rows = db.query(EconomyAccount).order_by(
            (EconomyAccount.balance + EconomyAccount.bank).desc(),
            EconomyAccount.user_id.asc(),
        ).limit(100).all()
        ids = [int(x.user_id) for x in rows]
        users = {x.id: x for x in db.query(User).filter(User.id.in_(ids)).all()} if ids else {}
        now = datetime.now(timezone.utc)
        refresh_after = now - timedelta(hours=24)

        for uid in ids:
            cached = users.get(uid)

            if cached and cached.profile_fetched_at:
                fetched_at = cached.profile_fetched_at
                if fetched_at.tzinfo is None:
                    fetched_at = fetched_at.replace(tzinfo=timezone.utc)
                needs_refresh = fetched_at < refresh_after
            else:
                needs_refresh = True

            # Refresh old generated placeholders, missing profiles, and stale
            # cached identities. Normal leaderboard visits reuse the DB cache.
            placeholder = bool(
                cached and (
                    not cached.username
                    or cached.username in {"Member", "Discord Member", "Unknown User"}
                    or re.fullmatch(r"Member\d+", cached.username or "")
                )
            )
            if cached and not needs_refresh and not placeholder:
                continue

            profile, err = bot_request(f"/users/{uid}")
            if profile:
                display_name = profile.get("global_name") or profile.get("username") or "Unknown User"
                discord_username = profile.get("username")
                avatar_hash = profile.get("avatar")

                if cached:
                    cached.username = display_name
                    cached.discord_username = discord_username
                    cached.avatar = avatar_hash
                    cached.profile_fetched_at = now
                else:
                    cached = User(
                        id=uid,
                        username=display_name,
                        discord_username=discord_username,
                        avatar=avatar_hash,
                        profile_fetched_at=now,
                    )
                    db.add(cached)
                    users[uid] = cached
            elif cached is None:
                # Cache an unresolved account as a safe public fallback so a
                # deleted/unreachable Discord account cannot trigger requests
                # on every leaderboard view.
                cached = User(
                    id=uid,
                    username="Unknown User",
                    discord_username=None,
                    avatar=None,
                    profile_fetched_at=now,
                )
                db.add(cached)
                users[uid] = cached

        try:
            db.commit()
        except Exception:
            db.rollback()

    return render_template(
        "leaderboard.html",
        **base_context(
            title="Global Leaderboard",
            subtitle="One ranking across the entire WoodsClub network.",
            rows=rows,
            users=users,
            avatar_url=avatar_url,
            global_board=True,
            guild=None,
        ),
    )


@bp.get("/global-shop")
def global_shop():
    r = require_login()
    if r: return r
    with SessionLocal() as db: items = db.query(ShopItem).order_by(ShopItem.price.asc()).all()
    return render_template("shop.html", **base_context(items=items))


@bp.route("/server/<int:gid>", methods=["GET"])
def server(gid):
    r = require_login()
    if r: return r
    g = user_guild(gid)
    if not g: abort(403)
    live, live_err = guild_live(gid)
    channels, ch_err = guild_channels(gid)
    roles, role_err = guild_roles(gid)
    with SessionLocal() as db:
        c = db.get(ServerConfig, gid)
        if not c: c = ServerConfig(guild_id=gid); db.add(c); db.commit()
        stats = {
            "warnings": db.query(Warning).filter_by(guild_id=gid).count(),
            "tickets": db.query(Ticket).filter_by(guild_id=gid, status="open").count(),
            "suggestions": db.query(Suggestion).filter_by(guild_id=gid, status="pending").count(),
            "members": (live or {}).get("approximate_member_count") or db.query(ServerMember).filter_by(guild_id=gid).count(),
            "commands": db.query(AnalyticsEvent).filter_by(guild_id=gid).count(),
        }
    merged = dict(g); merged["icon_url"] = icon_url(g); merged["member_count"] = stats["members"]
    return render_template("server.html", **base_context(guild=merged, live=live, live_error=live_err,
        channels=channels, channel_error=ch_err, roles=roles, role_error=role_err, config=c, stats=stats))


SECTION_FIELDS = {
    "welcome":"Welcome", "leave":"Leave", "moderation":"Moderation", "automod":"AutoMod",
    "security":"Security", "tickets":"Tickets", "suggestions":"Suggestions", "polls":"Polls",
    "announcements":"Announcements", "levels":"Levels & XP", "giveaways":"Giveaways", "roles":"Roles",
    "events":"Events", "birthdays":"Birthdays", "reminders":"Reminders", "analytics":"Analytics",
    "custom-commands":"Custom Commands", "audit":"Audit Log", "ai":"FRIDAY AI"
}


@bp.get("/gamepedia")
def gamepedia():
    """Public Gamepedia built directly from the live bot RPG catalogues."""
    from bot.rpg import (
        MONSTERS, MONSTER_ABILITIES, LOOT, EQUIPMENT,
        RPG_STORE_PRICES, RPG_STORE_FOOD, RPG_ENERGY_POTIONS,
    )

    monsters = []
    for key, emoji, name, level, hp, attack, defense, xp, coins, drops in MONSTERS:
        ability = MONSTER_ABILITIES.get(key)
        monsters.append({
            "key": key, "emoji": emoji, "name": name, "level": level,
            "hp": hp, "attack": attack, "defense": defense, "xp": xp, "coins": coins,
            "drops": [
                {"name": LOOT.get(item, ("", item, 0))[1], "min": low, "max": high}
                for item, low, high in drops
            ],
            "ability": ({
                "name": ability[0], "chance": round(ability[1] * 100),
                "multiplier": ability[2], "effect": ability[3], "strength": ability[4]
            } if ability else None),
        })

    equipment = []
    for key, item in EQUIPMENT.items():
        emoji, name, slot, level, atk, defense, speed, passive = item
        equipment.append({
            "key": key, "emoji": emoji, "name": name, "slot": slot,
            "level": level, "attack": atk, "defense": defense, "speed": speed,
            "passive": passive, "price": RPG_STORE_PRICES.get(name)
        })

    items = []
    for key, (emoji, name, price) in LOOT.items():
        items.append({"key": key, "emoji": emoji, "name": name, "kind": "Material", "price": price, "detail": "RPG hunting drop"})
    for emoji, name, detail, price, restore in RPG_STORE_FOOD:
        items.append({"key": name.lower().replace(" ", "_"), "emoji": emoji, "name": name, "kind": "Food", "price": price, "detail": f"{detail} Restores {restore} hunger."})
    for emoji, name, detail, price, energy in RPG_ENERGY_POTIONS:
        items.append({"key": name.lower().replace(" ", "_"), "emoji": emoji, "name": name, "kind": "Potion", "price": price, "detail": f"{detail} Restores {energy} energy."})

    games = [
        {"name":"Dungeon Raid","command":"/dungeon","players":"2–5","detail":"Team up to fight a dungeon guardian."},
        {"name":"Who's the Spy?","command":"/spy","players":"4–12","detail":"Give clues, identify the hidden spy and vote."},
        {"name":"Escape Room","command":"/escape","players":"2–8","detail":"Solve riddles and escape a sequence of rooms."},
        {"name":"Treasure Hunt","command":"/treasure","players":"2–20","detail":"Explore expeditions and discover rare treasures."},
        {"name":"Chess","command":"/chess","players":"2","detail":"Play chess with an interactive Discord board."},
        {"name":"Connect Four","command":"/connect4","players":"2","detail":"Drop discs and connect four in a row."},
    ]
    return render_template(
        "gamepedia.html", **base_context(),
        monsters=monsters, equipment=equipment, items=items, games=games,
        monster_count=len(monsters), equipment_count=len(equipment), item_count=len(items),
    )


@bp.get("/docs")
@bp.get("/docs/<section>")
def docs(section="overview"):
    allowed = {"overview", "getting-started", "tickets", "ai", "premium", "troubleshooting", "commands"}
    if section not in allowed:
        abort(404)
    return render_template("docs.html", **base_context(doc_section=section))


@bp.get("/setup")
def setup():
    return render_template("setup.html", **base_context())


@bp.route("/support", methods=["GET", "POST"])
@login_required
def support():
    if request.method == "POST":
        if request.form.get("csrf") != csrf_token():
            abort(400)
        request_type = request.form.get("request_type", "support").strip().lower()
        if request_type not in {"support", "bug", "report", "feature"}:
            request_type = "support"
        subject = request.form.get("subject", "").strip()[:200]
        message = request.form.get("message", "").strip()[:5000]
        guild_value = request.form.get("guild_id", "").strip()
        guild_id = int(guild_value) if guild_value.isdigit() else None
        if not subject or len(message) < 10:
            flash("Please provide a subject and at least 10 characters of detail.", "error")
            return redirect(url_for("main.support"))
        u = current_user()
        with SessionLocal() as db:
            db.add(SupportRequest(
                user_id=int(u["id"]),
                username=u.get("username", "Discord User"),
                request_type=request_type,
                subject=subject,
                message=message,
                guild_id=guild_id,
            ))
            db.commit()

        # Deliver the saved support request to the configured Discord channel.
        discord_error = None
        if not SUPPORT_CHANNEL_ID:
            discord_error = "SUPPORT_CHANNEL_ID is missing from the website environment."
            log.error("Support request %s saved, but Discord notification was skipped: %s", u["id"], discord_error)
        elif not DISCORD_TOKEN:
            discord_error = "DISCORD_TOKEN is missing from the website environment."
            log.error("Support request %s saved, but Discord notification was skipped: %s", u["id"], discord_error)
        else:
            _, discord_error = bot_request(
                f"/channels/{SUPPORT_CHANNEL_ID}/messages",
                method="POST",
                json={
                    "embeds": [{
                        "title": f"🛡️ New WoodsClub {request_type.replace('-', ' ').title()}",
                        "description": message[:4000],
                        "color": 0x8B5CF6,
                        "fields": [
                            {"name": "Subject", "value": subject[:1024], "inline": False},
                            {"name": "User", "value": f"{u.get('username', 'Discord User')} ({u['id']})", "inline": True},
                            {"name": "Server", "value": str(guild_id or "Not provided"), "inline": True},
                        ],
                        "footer": {"text": "WoodsClub Support • Made by Himanshu"},
                    }]
                },
            )
            if discord_error:
                log.error("Discord delivery failed for WoodsClub support request from user %s: %s", u["id"], discord_error)

        if discord_error:
            flash("Your support request was saved, but the Discord message could not be delivered. The website administrator must check the Discord bot token, support channel ID, and channel permissions.", "error")
        else:
            flash("Your support request was sent to the WoodsClub team and posted in the Discord support channel.", "success")
        return redirect(url_for("main.support"))
    return render_template("support.html", **base_context())


@bp.get("/status")
def status():
    now = datetime.now(timezone.utc)
    database_ok = False
    try:
        with SessionLocal() as db:
            db.execute(__import__("sqlalchemy").text("SELECT 1"))
        database_ok = True
    except Exception:
        log.exception("Status page database check failed")

    services = [
        {"name": "Website", "ok": True, "detail": "Web service responding"},
        {"name": "Database", "ok": database_ok, "detail": "PostgreSQL connection" if database_ok else "Database connection failed"},
    ]
    overall = "operational" if all(x["ok"] for x in services) else "degraded"
    return render_template("status.html", **base_context(
        services=services, overall=overall, checked_at=now
    ))

@bp.get("/api/status")
def api_status():
    database_ok = False
    try:
        with SessionLocal() as db:
            db.execute(__import__("sqlalchemy").text("SELECT 1"))
        database_ok = True
    except Exception:
        log.exception("API status database check failed")
    return jsonify({
        "status": "operational" if database_ok else "degraded",
        "website": True,
        "database": database_ok,
    })

@bp.route("/premium")
def premium():
    u = current_user()
    row = None

    if u:
        with SessionLocal() as db:
            row = db.get(PremiumUser, int(u["id"]))

    return render_template(
        "premium.html",
        **base_context(premium_row=row)
    )


@bp.route("/server/<int:gid>/feature/<feature>", methods=["GET","POST"])
def feature(gid, feature):
    r = require_login()
    if r: return r
    g = user_guild(gid)
    if not g: abort(403)
    if feature not in SECTION_FIELDS: abort(404)
    actor = current_user()
    channels, ch_err = guild_channels(gid)
    roles, role_err = guild_roles(gid)
    automod_rules, automod_error = (bot_request(f"/guilds/{gid}/auto-moderation/rules") if feature == "automod" else ([], None))
    if not isinstance(automod_rules, list):
        automod_rules = []

    # Check request security and Premium status before opening the main
    # configuration session. With a one-connection PostgreSQL pool, calling
    # is_premium() from inside this session would deadlock waiting for a
    # second connection held by the same request.
    prem = False
    if request.method == "POST":
        if request.form.get("csrf") != csrf_token(): abort(400)
        prem = is_premium(actor["id"])

    with SessionLocal() as db:
        c = db.get(ServerConfig, gid) or ServerConfig(guild_id=gid)
        sec = db.get(SecurityConfig, gid) or SecurityConfig(guild_id=gid)
        if request.method == "POST":
            if feature == "welcome":
                c.welcome_enabled = "enabled" in request.form
                channel_value = (request.form.get("channel") or "").strip()
                if channel_value.isdigit():
                    selected_id = int(channel_value)
                    valid_channel = any(
                        str(ch.get("id", "")) == channel_value and int(ch.get("type", -1)) in (0, 5)
                        for ch in channels
                    )
                    if valid_channel:
                        c.welcome_channel = selected_id
                    else:
                        flash("The selected welcome channel could not be verified. Your previously saved channel was kept.", "error")
                elif not ch_err:
                    c.welcome_channel = None
                else:
                    flash("Discord channels could not be loaded. Your previously saved welcome channel was kept.", "error")
                c.welcome_message = (request.form.get("message", c.welcome_message) or "").strip()[:2000]
                custom = dict(c.custom_data or {})
                custom["welcome_manager_id"] = int(actor["id"])
                c.custom_data = custom
                if prem:
                    c.welcome_embed = {
                        "title": request.form.get("title", "Welcome to WoodsClub").strip()[:256],
                        "description": request.form.get("embed_description", "").strip()[:4000],
                        "color": request.form.get("color", "#D4AF37").strip()[:16],
                        "footer": request.form.get("footer", FOOTER).strip()[:2048],
                        "thumbnail": request.form.get("thumbnail", "").strip()[:500],
                        "image": request.form.get("image", "").strip()[:500],
                    }
            elif feature == "leave":
                c.leave_enabled = "enabled" in request.form
                channel_value = (request.form.get("channel") or "").strip()
                if channel_value.isdigit():
                    selected_id = int(channel_value)
                    valid_channel = any(
                        str(ch.get("id", "")) == channel_value and int(ch.get("type", -1)) in (0, 5)
                        for ch in channels
                    )
                    if valid_channel:
                        c.leave_channel = selected_id
                    else:
                        flash("The selected leave channel could not be verified. Your previously saved channel was kept.", "error")
                elif not ch_err:
                    c.leave_channel = None
                else:
                    flash("Discord channels could not be loaded. Your previously saved leave channel was kept.", "error")
                c.leave_message = (request.form.get("message", c.leave_message) or "").strip()[:2000]
                custom = dict(c.custom_data or {})
                custom["leave_manager_id"] = int(actor["id"])
                c.custom_data = custom
                if prem:
                    c.leave_embed = {
                        "title": request.form.get("title", "Member left").strip()[:256],
                        "description": request.form.get("embed_description", "").strip()[:4000],
                        "color": request.form.get("color", "#F43F5E").strip()[:16],
                        "footer": request.form.get("footer", FOOTER).strip()[:2048],
                        "thumbnail": request.form.get("thumbnail", "").strip()[:500],
                        "image": request.form.get("image", "").strip()[:500],
                    }
            elif feature == "moderation":
                custom = dict(c.custom_data or {})
                log_value = (request.form.get("log_channel") or "").strip()
                if log_value.isdigit() and any(str(ch.get("id", "")) == log_value and int(ch.get("type", -1)) in (0, 5) for ch in channels):
                    custom["mod_log_channel"] = log_value
                elif not log_value and not ch_err:
                    custom["mod_log_channel"] = ""
                else:
                    flash("The moderation log channel could not be verified. Your previous selection was kept.", "error")
                custom["warn_dm"] = "warn_dm" in request.form
                c.custom_data = custom
            elif feature == "automod":
                perms = int(g.get("permissions", "0") or 0)
                if not (g.get("owner") or perms & 0x8 or perms & 0x20 or int(actor["id"]) == OWNER_ID):
                    abort(403)
                ok, native_error = sync_native_automod(gid, request.form)
                if not ok:
                    flash(native_error or "Discord AutoMod could not be updated.", "error")
                else:
                    flash("Discord native AutoMod rules were updated successfully.", "success")
                    automod_rules, automod_error = bot_request(f"/guilds/{gid}/auto-moderation/rules")
                    if not isinstance(automod_rules, list):
                        automod_rules = []
                    c.automod_enabled = bool(automod_rules)
                    c.anti_spam = "native_spam" in request.form
                    c.anti_links = "native_links" in request.form
            elif feature == "security":
                sec.invite_filter="invite_filter" in request.form; sec.raid_protection="raid_protection" in request.form; sec.mention_limit=max(1,int(request.form.get("mention_limit","5"))); sec.verification_level=request.form.get("verification_level","standard"); c.security_level=request.form.get("security_level","standard")
            elif feature == "tickets":
                # Ticket configuration is stored in ServerConfig.custom_data so the
                # website and Android bot always read the same durable configuration.
                c.ticket_enabled = "enabled" in request.form

                ticket_data = (c.custom_data or {}).copy()
                ticket_settings = ticket_data.get("tickets", {}).copy()
                manager_id = int(ticket_settings.get("manager_id") or ticket_settings.get("footer_owner") or actor["id"])
                ticket_settings["manager_id"] = manager_id

                def _ticket_words(value):
                    return len(re.findall(r"\S+", (value or "").strip()))

                def _valid_id(value, allowed_types=None):
                    if not str(value or "").isdigit():
                        return None
                    iv = int(value)
                    if allowed_types is None:
                        return iv
                    match = next((ch for ch in channels if int(ch.get("id", 0)) == iv), None)
                    if not match or int(match.get("type", -1)) not in allowed_types:
                        return None
                    return iv

                # Global/free settings.
                global_category = _valid_id(request.form.get("category"), {4})
                if global_category is not None:
                    c.ticket_category = global_category
                panel_channel = _valid_id(request.form.get("ticket_channel"), {0, 5})
                if panel_channel is not None:
                    ticket_settings["panel_channel"] = panel_channel
                elif "ticket_channel" in request.form and not request.form.get("ticket_channel"):
                    ticket_settings["panel_channel"] = None

                c.ticket_title = (request.form.get("title", c.ticket_title) or "Support Ticket").strip()[:256]
                description = (request.form.get("description", c.ticket_description) or "Select a support option below.").strip()
                if not prem and _ticket_words(description) > 50:
                    flash("Free Ticket message is limited to 50 words.", "error")
                    description = " ".join(description.split()[:50])
                c.ticket_description = description[:4096]

                ticket_settings["dropdown_enabled"] = "dropdown_enabled" in request.form
                ticket_settings["header"] = ticket_settings.get("header", c.ticket_title)
                ticket_settings["color"] = ticket_settings.get("color", "#8B5CF6")
                ticket_settings["button_text"] = ticket_settings.get("button_text", "Open Ticket")

                # Read all ticket cards from repeated form fields. Flask's
                # MultiDict preserves repeated values through getlist().
                ids = request.form.getlist("ticket_id")
                names = request.form.getlist("ticket_name")
                messages = request.form.getlist("ticket_message")
                emojis = request.form.getlist("ticket_emoji")
                categories = request.form.getlist("ticket_category")
                ticket_channels = request.form.getlist("ticket_panel_channel")
                call_flags = request.form.getlist("ticket_call_enabled")

                existing_defs = ticket_settings.get("definitions", [])
                if not isinstance(existing_defs, list):
                    existing_defs = []

                definitions = []
                count = max(len(names), len(ids), len(messages), len(emojis), len(categories), len(ticket_channels))
                for i in range(count):
                    old = existing_defs[i] if i < len(existing_defs) and isinstance(existing_defs[i], dict) else {}
                    type_id = (ids[i] if i < len(ids) else "").strip() or old.get("id") or secrets.token_hex(6)
                    name = (names[i] if i < len(names) else old.get("name") or f"Support {i+1}").strip()[:100]
                    message_text = (messages[i] if i < len(messages) else old.get("message") or "Please describe your issue and a member of the support team will help you.").strip()
                    emoji = (emojis[i] if i < len(emojis) else old.get("emoji") or "🎫").strip()[:100]
                    category_value = categories[i] if i < len(categories) else str(old.get("category_id") or c.ticket_category or "")
                    panel_value = ticket_channels[i] if i < len(ticket_channels) else str(old.get("panel_channel") or ticket_settings.get("panel_channel") or "")
                    category_id = _valid_id(category_value, {4}) or c.ticket_category
                    per_panel = _valid_id(panel_value, {0, 5}) or ticket_settings.get("panel_channel")
                    if not name:
                        name = f"Support {i+1}"
                    if not prem and _ticket_words(message_text) > 50:
                        flash(f"Free ticket '{name}' was trimmed to 50 words.", "error")
                        message_text = " ".join(message_text.split()[:50])
                    message_text = message_text[:4096]
                    definitions.append({
                        "id": str(type_id)[:100],
                        "name": name,
                        "message": message_text,
                        "emoji": emoji,
                        "category_id": int(category_id) if category_id else None,
                        "panel_channel": int(per_panel) if per_panel else None,
                        "call_enabled": (str(i) in call_flags) if call_flags else bool(old.get("call_enabled", False)),
                    })

                # A brand-new/legacy configuration always has at least one ticket.
                if not definitions:
                    definitions = [{
                        "id": secrets.token_hex(6),
                        "name": c.ticket_title or "Support",
                        "message": c.ticket_description or "Please describe your issue.",
                        "emoji": "🎫",
                        "category_id": int(c.ticket_category) if c.ticket_category else None,
                        "panel_channel": ticket_settings.get("panel_channel"),
                        "call_enabled": bool(ticket_settings.get("call_enabled", False)),
                    }]

                # Free users can edit only the first three active ticket types.
                # Keep any previously configured Premium-only types stored after
                # those three so renewal restores them automatically.
                if not prem:
                    premium_preserved = existing_defs[3:] if len(existing_defs) > 3 else []
                    if len(definitions) > 3:
                        definitions = definitions[:3]
                        flash("Free plan supports up to 3 active ticket types. Premium unlocks unlimited ticket types.", "error")
                    definitions = definitions + premium_preserved

                ticket_settings["definitions"] = definitions
                ticket_settings["call_enabled"] = "call_enabled" in request.form

                if prem:
                    header = (request.form.get("ticket_header", c.ticket_title) or c.ticket_title).strip()
                    ticket_settings["header"] = header[:256]
                    color = (request.form.get("ticket_color", "#8B5CF6") or "#8B5CF6").strip()
                    if not re.fullmatch(r"#?[0-9a-fA-F]{6}", color):
                        color = "#8B5CF6"
                    ticket_settings["color"] = "#" + color.lstrip("#").upper()
                    button_text = (request.form.get("ticket_button_text", "Open Ticket") or "Open Ticket").strip()
                    ticket_settings["button_text"] = button_text[:80] or "Open Ticket"

                    # Support roles use explicit checkbox values. This avoids the browser
                    # multi-select behaviour that was causing selections to appear
                    # selected before Save and then disappear after the page reload.
                    support_roles = []
                    if "support_roles_present" in request.form:
                        for value in request.form.getlist("support_role"):
                            if not str(value).isdigit():
                                continue
                            rid = int(value)
                            if any(int(role.get("id", 0)) == rid for role in roles):
                                if rid not in support_roles:
                                    support_roles.append(rid)
                        ticket_settings["support_roles"] = support_roles[:10]
                    else:
                        # Backward compatibility with older saved configurations.
                        legacy_roles = ticket_settings.get("support_roles") or []
                        if not legacy_roles and c.ticket_support_role:
                            legacy_roles = [int(c.ticket_support_role)]
                        ticket_settings["support_roles"] = [int(x) for x in legacy_roles if str(x).isdigit()][:10]

                    # Transcript channel is saved as the canonical value in both
                    # ServerConfig and custom_data. An empty selection explicitly
                    # clears it; a valid selected channel is preserved on reload.
                    transcript_value = (request.form.get("transcript") or "").strip()
                    if transcript_value and _valid_id(transcript_value, {0, 5, 10, 11, 12}) is not None:
                        transcript = int(transcript_value)
                        c.ticket_transcript_channel = transcript
                        ticket_settings["transcript_channel"] = transcript
                    elif not transcript_value and not ch_err:
                        c.ticket_transcript_channel = None
                        ticket_settings["transcript_channel"] = None
                    elif ch_err:
                        flash("Discord channels could not be loaded. Your saved transcript channel was kept.", "error")
                    else:
                        flash("The selected transcript channel could not be verified. Your saved channel was kept.", "error")
                    c.ticket_support_role = (ticket_settings.get("support_roles") or [None])[0]

                    footer = (request.form.get("footer", "") or "").strip()[:2048]
                    ticket_settings["footer"] = footer
                    ticket_settings["footer_owner"] = int(actor["id"]) if footer else None
                    ticket_settings["ai_enabled"] = "ticket_ai_enabled" in request.form
                    ticket_settings["ai_owner"] = int(actor["id"])
                    ticket_settings["claim_enabled"] = "ticket_claim_enabled" in request.form
                # Premium-only values are deliberately NOT overwritten by free users.
                # They remain stored but are ignored by the bot while Premium is inactive.

                ticket_data["tickets"] = ticket_settings
                c.custom_data = ticket_data

                # "Send ticket" posts the same combined panel to every configured
                # panel channel. If all ticket types use one channel, only one panel
                # is sent. This preserves the per-ticket channel choice without
                # splitting a combined dropdown into unrelated panels.
                if request.form.get("ticket_action") == "send_ticket":
                    definitions_for_panel = definitions if prem else definitions[:3]
                    unique_channels = []
                    for d in definitions_for_panel:
                        cid = d.get("panel_channel") or ticket_settings.get("panel_channel")
                        if cid and int(cid) not in unique_channels:
                            unique_channels.append(int(cid))
                    if not unique_channels and ticket_settings.get("panel_channel"):
                        unique_channels = [int(ticket_settings["panel_channel"])]

                    if not unique_channels:
                        flash("Select a valid ticket channel before sending the panel.", "error")
                    else:
                        effective_defs = definitions_for_panel
                        # When Premium has expired, expose a clear upgrade option if
                        # there are stored Premium-only definitions beyond the free 3.
                        locked_extra = (not prem and len(ticket_settings.get("definitions", [])) > 3)
                        panel_title = ticket_settings.get("header") if prem else (c.ticket_title or "Support Ticket")
                        panel_description = c.ticket_description or "Select a support option below."
                        footer_text = (ticket_settings.get("footer") if prem and ticket_settings.get("footer") else None) or "WoodsClub • Made by Himanshu • discord.gg/mXhtdxzkJ8"
                        color_text = ticket_settings.get("color", "#8B5CF6") if prem else "#8B5CF6"
                        try:
                            color_int = int(str(color_text).lstrip("#"), 16)
                        except ValueError:
                            color_int = 0x8B5CF6

                        def emoji_payload(value):
                            m = re.fullmatch(r"<(a?):([A-Za-z0-9_]+):(\d+)>", value or "")
                            if m:
                                return {"name": m.group(2), "id": m.group(3), "animated": bool(m.group(1))}
                            return {"name": (value or "🎫")[:100]}

                        page_size = 25
                        for target_id in unique_channels:
                            target = next((ch for ch in channels if int(ch.get("id", 0)) == target_id and int(ch.get("type", -1)) in (0, 5)), None)
                            if not target:
                                continue
                            options = []
                            for d in effective_defs[:page_size]:
                                options.append({
                                    "label": d["name"][:100],
                                    "value": d["id"][:100],
                                    "description": "Open " + d["name"][:90],
                                    "emoji": emoji_payload(d.get("emoji", "🎫")),
                                })
                            if locked_extra and len(options) < 25:
                                options.append({
                                    "label": "Premium Ticket Types",
                                    "value": "__premium__",
                                    "description": "🔒 Purchase Premium to activate additional ticket types.",
                                    "emoji": {"name": "🔒"},
                                })

                            components = []
                            if ticket_settings.get("dropdown_enabled", True):
                                components.append({"type": 1, "components": [{
                                    "type": 3,
                                    "custom_id": f"woodsclub:ticket:select:{gid}:0",
                                    "placeholder": "Select the ticket you want to open",
                                    "min_values": 1,
                                    "max_values": 1,
                                    "options": options,
                                }]})
                            else:
                                components.append({"type": 1, "components": [{
                                    "type": 2,
                                    "style": 1,
                                    "label": (ticket_settings.get("button_text") if prem else "Open Ticket")[:80],
                                    "emoji": {"name": "🎫"},
                                    "custom_id": "woodsclub:ticket:open",
                                }]})
                            if len(effective_defs) > 25:
                                components.append({"type": 1, "components": [
                                    {"type": 2, "style": 2, "label": "Previous", "custom_id": f"woodsclub:ticket:page:{gid}:0:prev", "disabled": True},
                                    {"type": 2, "style": 2, "label": "Next", "custom_id": f"woodsclub:ticket:page:{gid}:0:next"},
                                ]})
                            payload = {
                                "embeds": [{
                                    "title": str(panel_title)[:256],
                                    "description": str(panel_description)[:4096],
                                    "color": color_int,
                                    "footer": {"text": footer_text[:2048]},
                                }],
                                "components": components,
                            }
                            sent, err = bot_request(f"/channels/{target_id}/messages", method="POST", json=payload)
                            if err:
                                flash(f"Ticket panel could not be sent to #{target.get('name', 'selected channel')}: {err}", "error")
                            else:
                                flash(f"Ticket panel sent to #{target.get('name', 'selected channel')}.", "success")
            elif feature in {"suggestions", "announcements"}:
                channel_value = (request.form.get("channel") or "").strip()
                valid_channel = (
                    channel_value.isdigit()
                    and any(str(ch.get("id", "")) == channel_value and int(ch.get("type", -1)) in (0, 5) for ch in channels)
                )
                field_name = "suggestion_channel" if feature == "suggestions" else "announcement_channel"
                if valid_channel:
                    setattr(c, field_name, int(channel_value))
                elif not channel_value and not ch_err:
                    setattr(c, field_name, None)
                else:
                    flash("The selected channel could not be verified. Your previously saved channel was kept.", "error")
            elif feature == "levels":
                level_data = (c.custom_data or {}).copy()
                level_data["xp_enabled"] = "enabled" in request.form
                try:
                    level_data["xp_per_message"] = max(1, min(int(request.form.get("xp_per_message", "10")), 1000))
                except (TypeError, ValueError):
                    level_data["xp_per_message"] = 10

                channel_value = (request.form.get("channel") or "").strip()
                if channel_value.isdigit() and any(str(ch.get("id", "")) == channel_value and int(ch.get("type", -1)) in (0, 5) for ch in channels):
                    level_data["level_channel"] = int(channel_value)
                elif not channel_value and not ch_err:
                    level_data["level_channel"] = None
                else:
                    flash("The level-up channel could not be verified. Your previous selection was kept.", "error")

                message_text = (request.form.get("level_message", "🎉 {mention} reached **Level {level}** in {server}!") or "").strip()
                level_data["level_message"] = message_text[:1000] or "🎉 {mention} reached **Level {level}** in {server}!"
                level_data["levels_manager_id"] = int(actor["id"])

                existing_rewards = level_data.get("level_role_rewards", [])
                if not isinstance(existing_rewards, list):
                    existing_rewards = []

                reward_levels = request.form.getlist("reward_level")
                reward_roles = request.form.getlist("reward_role")
                parsed_rewards = []
                role_ids = {int(role.get("id", 0)) for role in roles if str(role.get("id", "")).isdigit() and role.get("name") != "@everyone" and not role.get("managed", False)}
                for index in range(max(len(reward_levels), len(reward_roles))):
                    level_value = reward_levels[index] if index < len(reward_levels) else ""
                    role_value = reward_roles[index] if index < len(reward_roles) else ""
                    if not str(level_value).isdigit() or not str(role_value).isdigit():
                        continue
                    reward_level = int(level_value)
                    reward_role = int(role_value)
                    if not (1 <= reward_level <= 10000) or reward_role not in role_ids:
                        continue
                    parsed_rewards.append({"level": reward_level, "role_id": reward_role})

                # One role reward per level. Keep the most recently submitted
                # selection when duplicate levels are present.
                deduped = {}
                for item in parsed_rewards:
                    deduped[int(item["level"])] = item
                submitted_rewards = [deduped[k] for k in sorted(deduped)]
                reward_limit = 20 if prem else 10

                if prem:
                    level_data["level_role_rewards"] = submitted_rewards[:20]
                    level_data["level_dm"] = "level_dm" in request.form
                else:
                    premium_preserved = [
                        x for x in existing_rewards[10:]
                        if isinstance(x, dict)
                    ]
                    level_data["level_role_rewards"] = submitted_rewards[:10] + premium_preserved
                    # Premium DM configuration is retained but ignored by the bot
                    # while the manager's Premium subscription is inactive.

                c.custom_data = level_data
            elif feature == "polls":
                channel_value = (request.form.get("channel") or "").strip()
                poll_data = dict(c.custom_data or {})
                valid_channel = (
                    channel_value.isdigit()
                    and any(str(ch.get("id", "")) == channel_value and int(ch.get("type", -1)) in (0, 5) for ch in channels)
                )
                if valid_channel:
                    poll_data["poll_channel"] = channel_value
                elif not channel_value and not ch_err:
                    poll_data["poll_channel"] = ""
                else:
                    flash("The selected poll channel could not be verified. Your previously saved channel was kept.", "error")
                c.custom_data = poll_data
            elif feature == "roles":
                if "channel" in request.form:
                    c.custom_data = {**(c.custom_data or {}), "role_menu_channel": request.form.get("channel", "")}
            elif feature == "ai":
                if not prem:
                    flash("FRIDAY AI is a Premium-only feature.", "error")
                    return redirect(url_for("main.feature", gid=gid, feature="ai"))

                # Store FRIDAY Chat settings in both the dedicated AIConfig row and
                # ServerConfig JSON. The JSON copy makes the website/bot contract
                # resilient if deployments are ever pointed at different DB drivers.
                ai_cfg = db.get(AIConfig, gid) or AIConfig(guild_id=gid)
                ai_cfg.configured_by = int(actor["id"])
                ai_cfg.enabled = "enabled" in request.form

                channel_value = (request.form.get("channel") or "").strip()
                if channel_value.isdigit() and any(str(ch.get("id", "")) == channel_value and int(ch.get("type", -1)) == 0 for ch in channels):
                    ai_cfg.channel_id = int(channel_value)
                elif not channel_value and not ch_err:
                    ai_cfg.channel_id = None
                else:
                    flash("The FRIDAY AI channel could not be verified. Your previous selection was kept.", "error")
                personality = request.form.get("personality", "friendly").strip().lower()
                allowed_personalities = {"friendly","developer","gaming","study","professional","funny","moderator","expert","custom"}
                ai_cfg.personality = personality if personality in allowed_personalities else "friendly"
                ai_cfg.custom_instructions = request.form.get("custom_instructions", "").strip()[:3000]
                ai_cfg.mention_only = "mention_only" in request.form
                try:
                    history_limit = int(request.form.get("history_limit", "8"))
                except (TypeError, ValueError):
                    history_limit = 8
                ai_cfg.history_limit = max(1, min(history_limit, 8))
                db.add(ai_cfg)

                existing = (c.custom_data or {}).copy()
                friday = existing.get("friday_ai", {}).copy()
                friday["configured_by"] = int(actor["id"])
                friday["chat"] = {
                    "configured_by": ai_cfg.configured_by,
                    "enabled": ai_cfg.enabled,
                    "channel_id": ai_cfg.channel_id,
                    "personality": ai_cfg.personality,
                    "custom_instructions": ai_cfg.custom_instructions,
                    "mention_only": ai_cfg.mention_only,
                    "history_limit": ai_cfg.history_limit,
                }
                feature_names = ["faq","moderation","welcome","ticket","announcement","summary","translation","code","stats"]
                features = friday.get("features", {})
                for name in feature_names:
                    old = features.get(name, {}).copy()
                    old["enabled"] = request.form.get(name + "_enabled") == "on"
                    value = (request.form.get(name + "_channel") or "").strip()
                    if value.isdigit() and any(str(ch.get("id", "")) == value and int(ch.get("type", -1)) == 0 for ch in channels):
                        old["channel_id"] = int(value)
                    elif not value and not ch_err:
                        old["channel_id"] = None
                    else:
                        flash(f"The FRIDAY {name} channel could not be verified. Its previous selection was kept.", "error")
                    features[name] = old
                faq = features.get("faq", {})
                faq["knowledge"] = request.form.get("faq_knowledge", "").strip()[:6000]
                features["faq"] = faq
                moderation = features.get("moderation", {})
                log_value = (request.form.get("moderation_log_channel") or "").strip()
                if log_value.isdigit() and any(str(ch.get("id", "")) == log_value and int(ch.get("type", -1)) == 0 for ch in channels):
                    moderation["log_channel"] = int(log_value)
                elif not log_value and not ch_err:
                    moderation["log_channel"] = None
                else:
                    flash("The FRIDAY moderation log channel could not be verified. Its previous selection was kept.", "error")
                features["moderation"] = moderation
                translation = features.get("translation", {})
                translation["language"] = request.form.get("translation_language", "English").strip()[:50] or "English"
                features["translation"] = translation
                friday["features"] = features
                c.custom_data = {**(c.custom_data or {}), "friday_ai": friday}


            elif feature == "general": c.public_page="public_page" in request.form
            db.add(c); db.add(sec); db.commit()
            flash("Saved to WoodsClub.","success")
        data={"custom_data":c.custom_data or {}}
        ai_config = db.get(AIConfig, gid) if feature == "ai" else None
        friday_ai = (c.custom_data or {}).get("friday_ai", {}) if feature == "ai" else {}
    if request.method == "POST":
        audit(gid, actor["id"], f"server.{feature}.update", "Website configuration")
    return render_template("feature.html", **base_context(guild=g, feature=feature, title=SECTION_FIELDS[feature], config=c, security=sec, channels=channels, roles=roles, channel_error=ch_err, role_error=role_err, data=data, ai_config=ai_config, friday_ai=friday_ai, premium_user=is_premium(actor["id"]), automod_rules=automod_rules, automod_error=automod_error))


@bp.get("/server/<int:gid>/leaderboard")
def server_leaderboard(gid):
    r=require_login()
    if r:return r
    g=user_guild(gid)
    if not g: abort(403)
    with SessionLocal() as db:
        rows = db.query(LevelProfile).filter_by(guild_id=gid).order_by(
            LevelProfile.level.desc(), LevelProfile.xp.desc()
        ).limit(100).all()
        ids = [int(x.user_id) for x in rows]
        users = {x.id: x for x in db.query(User).filter(User.id.in_(ids)).all()} if ids else {}

        for uid in ids:
            cached = users.get(uid)
            if cached and cached.username and cached.username not in {"Member", "Discord Member"} and cached.avatar:
                continue

            profile, err = bot_request(f"/users/{uid}")
            if not profile or err:
                continue

            display_name = profile.get("global_name") or profile.get("username") or "Discord Member"
            avatar_hash = profile.get("avatar")

            if cached:
                cached.username = display_name
                cached.avatar = avatar_hash
            else:
                cached = User(id=uid, username=display_name, avatar=avatar_hash)
                db.add(cached)
                users[uid] = cached

        try:
            db.commit()
        except Exception:
            db.rollback()

    return render_template(
        "leaderboard.html",
        **base_context(
            title=f"{g['name']} Leaderboard",
            subtitle="Per-server XP progression.",
            rows=rows,
            users=users,
            avatar_url=avatar_url,
            global_board=False,
            guild=g,
        ),
    )


@bp.route("/server/<int:gid>/manage/<feature>", methods=["GET","POST"])
def manage(gid,feature):
    r=require_login()
    if r:return r
    g=user_guild(gid)
    if not g: abort(403)
    actor = current_user()
    allowed={"custom-commands","giveaways","events","birthdays","reminders","suggestions","tickets","analytics","audit","roles"}
    if feature not in allowed: abort(404)
    claim_channels, claim_channel_error = guild_channels(gid) if feature == "giveaways" else ([], None)
    claim_roles, claim_role_error = guild_roles(gid) if feature == "giveaways" else ([], None)
    # Resolve Premium before opening the management session. The PostgreSQL
    # pool is intentionally limited to one connection per serverless instance.
    manage_premium = is_premium(actor["id"]) if feature in {"custom-commands", "giveaways"} else False
    with SessionLocal() as db:
        if request.method=="POST":
            if request.form.get("csrf") != csrf_token(): abort(400)
            if feature=="custom-commands":
                # Custom Commands are Premium-only. Ownership is stored on each
                # command so expiry can disable only this user's commands.
                if not manage_premium:
                    flash("Custom Commands are a Premium-only feature.", "error")
                    return redirect(url_for("main.manage", gid=gid, feature=feature))

                trig=request.form.get("trigger","").strip().lower().lstrip("!"); resp=request.form.get("response","").strip()
                if trig and resp:
                    existing=db.query(CustomCommand).filter_by(guild_id=gid,trigger=trig).first()
                    if existing:
                        existing.response=resp
                        existing.enabled="enabled" in request.form
                        existing.created_by=int(actor["id"])
                    else:
                        db.add(CustomCommand(
                            guild_id=gid,
                            created_by=int(actor["id"]),
                            trigger=trig,
                            response=resp,
                            enabled=True,
                        ))
            elif feature=="suggestions":
                row=db.get(Suggestion,int(request.form["id"]));
                if row: row.status=request.form.get("status","pending")
            elif feature=="giveaways":
                if not (manage_premium or bool(g.get("owner")) or int(actor["id"]) == OWNER_ID):
                    flash("Giveaway reward claim panels are a Premium feature. A server owner can also configure them.", "error")
                    return redirect(url_for("main.manage", gid=gid, feature=feature))
                config = db.get(ServerConfig, gid)
                if not config:
                    config = ServerConfig(guild_id=gid)
                    db.add(config)
                    db.flush()
                custom = dict(config.custom_data or {})
                claim_cfg = dict(custom.get("giveaway_claim", {}))
                raw_channel = request.form.get("claim_channel", "")
                valid_channel = next((x for x in claim_channels if str(x.get("id")) == raw_channel and int(x.get("type", -1)) in (0, 5)), None)
                if raw_channel and not valid_channel:
                    flash("Choose a valid text or announcement channel.", "error")
                elif valid_channel:
                    claim_cfg["channel_id"] = int(valid_channel["id"])
                elif "claim_channel" in request.form:
                    claim_cfg["channel_id"] = None

                valid_role_ids = {str(x.get("id")) for x in claim_roles}
                selected_roles = [int(x) for x in request.form.getlist("claim_support_roles") if x in valid_role_ids and int(x) != int(gid)]
                claim_cfg["support_roles"] = selected_roles[:10]

                claim_custom_allowed = manage_premium or bool(g.get("owner")) or int(actor["id"]) == OWNER_ID
                if claim_custom_allowed:
                    claim_cfg["owner_bypass"] = bool(g.get("owner")) or int(actor["id"]) == OWNER_ID
                    claim_cfg["title"] = (request.form.get("claim_title", claim_cfg.get("title", "Giveaway Reward Claim")) or "Giveaway Reward Claim").strip()[:256]
                    claim_cfg["message"] = (request.form.get("claim_message", claim_cfg.get("message", "A winner has opened a reward claim. Staff, please verify the winner and deliver the prize.")) or "").strip()[:3500]
                    claim_cfg["button_label"] = (request.form.get("claim_button_label", claim_cfg.get("button_label", "Claim Giveaway Reward")) or "Claim Giveaway Reward").strip()[:80]
                    claim_cfg["manager_id"] = int(actor["id"])
                custom["giveaway_claim"] = claim_cfg
                config.custom_data = custom
                db.commit()

                if request.form.get("claim_action") == "publish":
                    channel_id = claim_cfg.get("channel_id")
                    if not channel_id:
                        flash("Select a claim channel before publishing the panel.", "error")
                    else:
                        title = claim_cfg.get("title") if (manage_premium or bool(g.get("owner")) or int(actor["id"]) == OWNER_ID) else "Giveaway Reward Claims"
                        description = claim_cfg.get("message") if (manage_premium or bool(g.get("owner")) or int(actor["id"]) == OWNER_ID) else "Won a recent WoodsClub giveaway? Click below to open a private reward claim ticket."
                        button_label = claim_cfg.get("button_label") if (manage_premium or bool(g.get("owner")) or int(actor["id"]) == OWNER_ID) else "Claim Giveaway Reward"
                        payload = {
                            "embeds": [{
                                "title": title or "Giveaway Reward Claims",
                                "description": description or "Click below to claim your giveaway reward.",
                                "color": 13938487,
                                "footer": {"text": "WoodsClub • Giveaway Reward Claims"}
                            }],
                            "components": [{
                                "type": 1,
                                "components": [{
                                    "type": 2,
                                    "style": 3,
                                    "label": (button_label or "Claim Giveaway Reward")[:80],
                                    "emoji": {"name": "🎁"},
                                    "custom_id": "woodsclub:giveaway-claim:open"
                                }]
                            }]
                        }
                        sent, err = bot_request(f"/channels/{int(channel_id)}/messages", method="POST", json=payload)
                        if err:
                            flash("Giveaway claim panel could not be published. Check the bot's channel permissions.", "error")
                        else:
                            claim_cfg["panel_message_id"] = int(sent.get("id", 0)) if sent else None
                            custom["giveaway_claim"] = claim_cfg
                            config.custom_data = custom
                            db.commit()
                            flash("Giveaway claim panel published.", "success")
                else:
                    flash("Giveaway claim settings saved.", "success")
            elif feature=="roles":
                pass
            db.commit()
        if feature=="custom-commands": data=db.query(CustomCommand).filter_by(guild_id=gid).order_by(CustomCommand.trigger).all()
        elif feature=="suggestions": data=db.query(Suggestion).filter_by(guild_id=gid).order_by(Suggestion.created_at.desc()).limit(100).all()
        elif feature=="tickets": data=db.query(Ticket).filter_by(guild_id=gid).order_by(Ticket.created_at.desc()).limit(100).all()
        elif feature=="giveaways":
            data=db.query(Giveaway).filter_by(guild_id=gid).order_by(Giveaway.id.desc()).limit(100).all()
            claims=db.query(GiveawayClaim).filter_by(guild_id=gid).order_by(GiveawayClaim.claimed_at.desc()).limit(100).all()
            config=db.get(ServerConfig,gid)
            giveaway_claim_settings=dict((config.custom_data or {}).get("giveaway_claim",{})) if config else {}
        elif feature=="analytics": data=db.query(AnalyticsEvent).filter_by(guild_id=gid).order_by(AnalyticsEvent.created_at.desc()).limit(100).all()
        elif feature=="audit": data=db.query(AuditLog).filter_by(guild_id=gid).order_by(AuditLog.created_at.desc()).limit(100).all()
        elif feature=="roles": data,_=guild_roles(gid)
        else: data=db.query(Event if feature=="events" else Birthday if feature=="birthdays" else Giveaway).filter_by(guild_id=gid).order_by(getattr(Event if feature=="events" else Birthday if feature=="birthdays" else Giveaway,"id",None).desc() if feature not in ("birthdays",) else Birthday.user_id.desc()).limit(100).all()
    if request.method == "POST":
        audit(gid, actor["id"], f"manage.{feature}", "Website action")
    extra = {}
    if feature == "giveaways":
        extra = dict(
            claim_channels=claim_channels,
            claim_channel_error=claim_channel_error,
            claim_roles=claim_roles,
            claim_role_error=claim_role_error,
            claims=claims,
            giveaway_claim_settings=giveaway_claim_settings,
            claim_custom_allowed=manage_premium or bool(g.get("owner")) or int(actor["id"]) == OWNER_ID,
        )
    return render_template("management.html", **base_context(guild=g,feature=feature,data=data,**extra))




def _selected_role_ids(form, field_name, valid_role_ids, maximum=25):
    """Return only selectable, existing, non-managed role IDs as strings."""
    result = []
    for raw in form.getlist(field_name):
        value = str(raw).strip()
        if value in valid_role_ids and value not in result:
            result.append(value)
    return result[:maximum]


@bp.route("/server/<int:gid>/role-management", methods=["GET", "POST"])
def role_management(gid):
    required = require_login()
    if required:
        return required
    guild = user_guild(gid)
    if not guild:
        abort(403)
    actor = current_user()
    roles, role_error = guild_roles(gid)
    channels, channel_error = guild_channels(gid)
    valid_roles = {
        str(role.get("id")) for role in roles
        if str(role.get("id")) != str(gid) and not role.get("managed")
    }
    valid_text_channels = {
        str(channel.get("id")) for channel in channels
        if int(channel.get("type", -1)) in (0, 5)
    }

    with SessionLocal() as db:
        config = db.get(ServerConfig, gid)
        if config is None:
            config = ServerConfig(guild_id=gid)
            db.add(config)
            db.flush()
        custom = dict(config.custom_data or {})
        saved = dict(custom.get("role_management") or {})

        if request.method == "POST":
            if request.form.get("csrf") != csrf_token():
                abort(400)
            if role_error:
                flash("Discord roles could not be verified. Your existing role selections were kept.", "error")
                return redirect(url_for("main.role_management", gid=gid))
            join = dict(saved.get("join_roles") or {})
            join.update({
                "member_join_enabled": "member_join_enabled" in request.form,
                "member_role_ids": _selected_role_ids(request.form, "member_role_ids", valid_roles),
                "bot_join_enabled": "bot_join_enabled" in request.form,
                "bot_role_ids": _selected_role_ids(request.form, "bot_role_ids", valid_roles),
            })
            automatic = dict(saved.get("automatic") or {})
            automatic.update({
                "invite_enabled": "invite_enabled" in request.form,
                "booster_enabled": "booster_enabled" in request.form,
                "booster_role_ids": _selected_role_ids(request.form, "booster_role_ids", valid_roles),
                "verification_enabled": "verification_enabled" in request.form,
                "verification_role_ids": _selected_role_ids(request.form, "verification_role_ids", valid_roles),
                "account_age_enabled": "account_age_enabled" in request.form,
                "account_age_role_ids": _selected_role_ids(request.form, "account_age_role_ids", valid_roles),
                "membership_age_enabled": "membership_age_enabled" in request.form,
                "membership_age_role_ids": _selected_role_ids(request.form, "membership_age_role_ids", valid_roles),
            })
            try:
                automatic["account_age_days"] = max(0, min(3650, int(request.form.get("account_age_days", "30"))))
                automatic["membership_age_days"] = max(1, min(3650, int(request.form.get("membership_age_days", "7"))))
                temporary_duration = max(1, min(525600, int(request.form.get("temporary_duration", "1440"))))
                self_role_limit = max(1, min(25, int(request.form.get("self_role_limit", "5"))))
            except (TypeError, ValueError):
                flash("Enter valid whole-number limits for age, duration and role selection.", "error")
                return redirect(url_for("main.role_management", gid=gid))

            milestones = []
            invalid_milestone = False
            for line in request.form.get("invite_milestones", "").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    threshold_text, role_text = line.split(":", 1)
                    threshold = int(threshold_text.strip())
                    role_id = str(int(role_text.strip()))
                except (ValueError, TypeError):
                    invalid_milestone = True
                    break
                if threshold < 1 or role_id not in valid_roles:
                    invalid_milestone = True
                    break
                milestones.append({"invites": threshold, "role_id": role_id})
            if invalid_milestone:
                flash("Invite milestones must use valid entries such as 5:ROLE_ID, with an existing assignable role.", "error")
                return redirect(url_for("main.role_management", gid=gid))
            automatic["invite_milestones"] = sorted(
                {item["invites"]: item for item in milestones}.values(),
                key=lambda item: item["invites"],
            )[:25]

            self_roles = dict(saved.get("self_roles") or {})
            self_roles.update({
                "enabled": "self_roles_enabled" in request.form,
                "role_ids": _selected_role_ids(request.form, "self_role_ids", valid_roles),
                "mode": request.form.get("self_role_mode", "multiple") if request.form.get("self_role_mode") in {"multiple", "exclusive"} else "multiple",
                "presentation": request.form.get("self_role_presentation", "dropdown") if request.form.get("self_role_presentation") in {"dropdown", "buttons", "reactions"} else "dropdown",
                "limit": self_role_limit,
            })
            temporary = dict(saved.get("temporary") or {})
            temporary.update({
                "enabled": "temporary_enabled" in request.form,
                "default_duration_minutes": temporary_duration,
            })
            advanced = dict(saved.get("advanced") or {})
            for key in (
                "invite_enabled", "custom_rules_enabled", "auto_removal_enabled",
                "sync_enabled", "scheduled_enabled", "activity_enabled",
                "milestones_enabled", "rotation_enabled", "language_enabled",
            ):
                advanced[key] = key in request.form
            advanced["sync_role_ids"] = _selected_role_ids(request.form, "sync_role_ids", valid_roles)

            log_channel = str(request.form.get("log_channel_id", "")).strip()
            if channel_error:
                flash("Discord channels could not be verified. Your previous role log channel was kept.", "error")
            elif log_channel and log_channel not in valid_text_channels:
                flash("The selected role log channel is invalid. Your previous channel was kept.", "error")
            else:
                saved["log_channel_id"] = log_channel or None
            saved.update({
                "join_roles": join,
                "automatic": automatic,
                "self_roles": self_roles,
                "temporary": temporary,
                "advanced": advanced,
                "logs_enabled": "logs_enabled" in request.form,
                "configured_by": int(actor["id"]),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            })
            custom["role_management"] = saved
            config.custom_data = custom
            db.add(AuditLog(guild_id=gid, actor_id=int(actor["id"]), action="server.roles.update", details="Role Management configuration"))
            db.commit()
            flash("Role Management settings saved for this server.", "success")
            return redirect(url_for("main.role_management", gid=gid))

    return render_template(
        "role_management.html",
        **base_context(
            guild=guild,
            roles=roles,
            channels=channels,
            role_config=saved,
            role_error=role_error,
            channel_error=channel_error,
        ),
    )




@bp.post("/server/<int:gid>/role-management/temporary")
def role_management_temporary(gid):
    required = require_login()
    if required:
        return required
    guild = user_guild(gid)
    if not guild:
        abort(403)
    if request.form.get("csrf") != csrf_token():
        abort(400)

    try:
        member_id = int(request.form.get("member_id", "0"))
        role_id = int(request.form.get("role_id", "0"))
        duration = max(1, min(525600, int(request.form.get("duration_minutes", "1440"))))
    except (TypeError, ValueError):
        flash("Enter a valid Discord member ID, role and duration.", "error")
        return redirect(url_for("main.role_management", gid=gid))

    roles, role_error = guild_roles(gid)
    if role_error:
        flash("Discord roles could not be verified. No role was assigned.", "error")
        return redirect(url_for("main.role_management", gid=gid))
    role = next((item for item in roles if int(item.get("id", 0)) == role_id), None)
    if not role or role_id == gid or role.get("managed"):
        flash("Choose an existing, assignable server role.", "error")
        return redirect(url_for("main.role_management", gid=gid))

    bot_user, error = bot_request("/users/@me")
    if error or not bot_user:
        flash("WoodsClub could not verify its bot account.", "error")
        return redirect(url_for("main.role_management", gid=gid))
    bot_member, error = bot_request(f"/guilds/{gid}/members/{int(bot_user['id'])}")
    if error or not bot_member:
        flash("WoodsClub could not read its own server role hierarchy.", "error")
        return redirect(url_for("main.role_management", gid=gid))
    bot_role_ids = {str(x) for x in bot_member.get("roles", [])}
    bot_top = max(
        (int(item.get("position", 0)) for item in roles if str(item.get("id")) in bot_role_ids),
        default=0,
    )
    if int(role.get("position", 0)) >= bot_top:
        flash("WoodsClub's highest role must be above the temporary role.", "error")
        return redirect(url_for("main.role_management", gid=gid))

    member, error = bot_request(f"/guilds/{gid}/members/{member_id}")
    if error or not member:
        flash("That member could not be found in this server.", "error")
        return redirect(url_for("main.role_management", gid=gid))
    existing_roles = [str(x) for x in member.get("roles", [])]
    if str(role_id) in existing_roles:
        flash("That member already has this role. It was not changed to avoid removing a permanent role later.", "error")
        return redirect(url_for("main.role_management", gid=gid))

    updated_roles = existing_roles + [str(role_id)]
    _, error = bot_request(
        f"/guilds/{gid}/members/{member_id}",
        method="PATCH",
        json={"roles": updated_roles},
    )
    if error:
        flash("Discord rejected the temporary role assignment. Check Manage Roles and role hierarchy.", "error")
        return redirect(url_for("main.role_management", gid=gid))

    expires_at = datetime.now(timezone.utc) + timedelta(minutes=duration)
    try:
        with SessionLocal() as db:
            config = db.get(ServerConfig, gid)
            if config is None:
                config = ServerConfig(guild_id=gid)
                db.add(config)
                db.flush()
            custom = dict(config.custom_data or {})
            role_cfg = dict(custom.get("role_management") or {})
            temporary = dict(role_cfg.get("temporary") or {})
            if not temporary.get("enabled"):
                raise ValueError("Temporary Roles are disabled. Enable and save them first.")
            assignments = list(role_cfg.get("temporary_assignments") or [])
            assignments = [
                item for item in assignments
                if not (str(item.get("member_id")) == str(member_id) and str(item.get("role_id")) == str(role_id))
            ]
            assignments.append({
                "member_id": member_id,
                "role_id": role_id,
                "assigned_by": int(current_user()["id"]),
                "expires_at": expires_at.isoformat(),
            })
            role_cfg["temporary_assignments"] = assignments
            custom["role_management"] = role_cfg
            config.custom_data = custom
            db.add(AuditLog(guild_id=gid, actor_id=int(current_user()["id"]), action="server.roles.temporary.assign", details=f"Member {member_id}, role {role_id}, duration {duration} minutes"))
            db.commit()
    except Exception:
        log.exception("Temporary role record could not be saved; attempting Discord rollback")
        bot_request(
            f"/guilds/{gid}/members/{member_id}",
            method="PATCH",
            json={"roles": existing_roles},
        )
        flash("The temporary-role record could not be saved. The Discord role assignment was rolled back.", "error")
        return redirect(url_for("main.role_management", gid=gid))

    flash(f"Temporary role assigned. It expires in {duration} minutes.", "success")
    return redirect(url_for("main.role_management", gid=gid))


@bp.post("/server/<int:gid>/role-management/publish")
def role_management_publish(gid):
    required = require_login()
    if required:
        return required
    guild = user_guild(gid)
    if not guild:
        abort(403)
    if request.form.get("csrf") != csrf_token():
        abort(400)

    channel_id = str(request.form.get("self_role_channel_id", "")).strip()
    channels, channel_error = guild_channels(gid)
    channel = next(
        (item for item in channels if str(item.get("id")) == channel_id and int(item.get("type", -1)) in (0, 5)),
        None,
    )
    if channel_error or not channel:
        flash("Select a valid text channel that WoodsClub can access.", "error")
        return redirect(url_for("main.role_management", gid=gid))

    with SessionLocal() as db:
        config = db.get(ServerConfig, gid)
        custom = dict(config.custom_data or {}) if config else {}
        role_cfg = dict(custom.get("role_management") or {})
        self_roles = dict(role_cfg.get("self_roles") or {})
        if not self_roles.get("enabled"):
            flash("Enable Self Roles and save the settings before publishing the menu.", "error")
            return redirect(url_for("main.role_management", gid=gid))
        allowed_ids = [str(x) for x in self_roles.get("role_ids", [])][:25]
        if not allowed_ids:
            flash("Select at least one allowed self role before publishing.", "error")
            return redirect(url_for("main.role_management", gid=gid))
        try:
            maximum = max(1, min(25, int(self_roles.get("limit", 5))))
        except (TypeError, ValueError):
            maximum = 5
        if self_roles.get("mode") == "exclusive":
            maximum = 1
        maximum = min(maximum, len(allowed_ids))
        presentation = self_roles.get("presentation", "dropdown")
        previous_message_id = self_roles.get("panel_message_id")
        previous_channel_id = str(self_roles.get("channel_id") or "")

    roles, role_error = guild_roles(gid)
    if role_error:
        flash("Discord roles could not be verified. The existing menu was not changed.", "error")
        return redirect(url_for("main.role_management", gid=gid))
    role_lookup = {
        str(item.get("id")): item for item in roles
        if str(item.get("id")) != str(gid) and not item.get("managed")
    }
    options = [
        {
            "label": str(role_lookup[rid].get("name", "Role"))[:100],
            "value": rid,
            "description": f"Select or remove {str(role_lookup[rid].get('name', 'this role'))[:90]}",
        }
        for rid in allowed_ids if rid in role_lookup
    ]
    if not options:
        flash("None of the configured self roles are currently assignable.", "error")
        return redirect(url_for("main.role_management", gid=gid))

    reaction_emojis = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟", "🇦", "🇧", "🇨", "🇩", "🇪", "🇫", "🇬", "🇭", "🇮", "🇯", "🇰", "🇱", "🇲", "🇳", "🇴"]
    reaction_roles = []
    if presentation == "buttons":
        rows = []
        for offset in range(0, min(len(options), 25), 5):
            row_components = []
            for option in options[offset:offset + 5]:
                row_components.append({
                    "type": 2,
                    "style": 2,
                    "label": option["label"][:80],
                    "custom_id": f"woodsclub:selfrolebtn:{gid}:{option['value']}",
                })
            rows.append({"type": 1, "components": row_components})
        components = rows
        description = "Click a role button to add or remove that role."
    elif presentation == "reactions":
        for index, option in enumerate(options[:25]):
            reaction_roles.append({"emoji": reaction_emojis[index], "role_id": option["value"]})
        components = []
        description = "\\n".join(
            f"{item['emoji']} — **{next((opt['label'] for opt in options if opt['value'] == item['role_id']), 'Role')}**"
            for item in reaction_roles
        ) + "\\n\\nReact to add or remove the corresponding role."
    else:
        components = [{
            "type": 1,
            "components": [{
                "type": 3,
                "custom_id": f"woodsclub:selfroles:{gid}",
                "placeholder": "Choose your roles",
                "min_values": 0,
                "max_values": min(maximum, len(options)),
                "options": options,
            }],
        }]
        description = "Use the dropdown below to add or remove your selectable server roles."

    payload = {
        "embeds": [{
            "title": "🎭 Choose Your Roles",
            "description": description,
            "color": 13938487,
            "footer": {"text": "WoodsClub • Self Roles"},
        }],
        "components": components,
    }

    message = None
    error = None
    if presentation == "reactions" and previous_message_id and previous_channel_id == channel_id:
        bot_request(
            f"/channels/{channel_id}/messages/{int(previous_message_id)}",
            method="DELETE",
        )
    elif previous_message_id and previous_channel_id == channel_id:
        message, error = bot_request(
            f"/channels/{channel_id}/messages/{int(previous_message_id)}",
            method="PATCH",
            json=payload,
        )
    if error or message is None:
        message, error = bot_request(
            f"/channels/{channel_id}/messages",
            method="POST",
            json=payload,
        )
    if presentation == "reactions" and message:
        from urllib.parse import quote
        successfully_added = []
        for item in reaction_roles:
            _, reaction_error = bot_request(
                f"/channels/{channel_id}/messages/{int(message['id'])}/reactions/{quote(item['emoji'], safe='')}/@me",
                method="PUT",
            )
            if not reaction_error:
                successfully_added.append(item)
        reaction_roles = successfully_added
    if error or not message:
        flash("WoodsClub could not publish the role menu. Check its View Channel and Send Messages permissions.", "error")
        return redirect(url_for("main.role_management", gid=gid))

    with SessionLocal() as db:
        config = db.get(ServerConfig, gid)
        if config is None:
            config = ServerConfig(guild_id=gid)
            db.add(config)
            db.flush()
        custom = dict(config.custom_data or {})
        role_cfg = dict(custom.get("role_management") or {})
        self_roles = dict(role_cfg.get("self_roles") or {})
        self_roles["channel_id"] = channel_id
        self_roles["panel_message_id"] = str(message.get("id") or previous_message_id or "")
        self_roles["reaction_roles"] = reaction_roles
        role_cfg["self_roles"] = self_roles
        custom["role_management"] = role_cfg
        config.custom_data = custom
        db.add(AuditLog(guild_id=gid, actor_id=int(current_user()["id"]), action="server.roles.publish", details="Published self-role dropdown"))
        db.commit()

    flash("Self-role dropdown published successfully.", "success")
    return redirect(url_for("main.role_management", gid=gid))


@bp.route("/server/<int:gid>/music-system", methods=["GET", "POST"])
def music_system(gid):
    required = require_login()
    if required:
        return required
    guild = user_guild(gid)
    if not guild:
        abort(403)
    actor = current_user()
    premium_user = is_premium(actor["id"])
    raw_channels, channel_error = bot_request(f"/guilds/{gid}/channels")
    channels = raw_channels if isinstance(raw_channels, list) else []
    voice_channels = [x for x in channels if int(x.get("type", -1)) == 2]
    valid_voice_ids = {str(x.get("id")) for x in voice_channels}
    channel_names = {str(x.get("id")): str(x.get("name", "Voice channel")) for x in voice_channels}

    with SessionLocal() as db:
        config = db.get(ServerConfig, gid)
        if config is None:
            config = ServerConfig(guild_id=gid)
            db.add(config)
            db.flush()
        custom = dict(config.custom_data or {})
        music = dict(custom.get("music_system") or {})

        if request.method == "POST":
            if request.form.get("csrf") != csrf_token():
                abort(400)
            if music.get("premium_required") and not premium_user:
                music["enabled"] = False
                custom["music_system"] = music
                config.custom_data = custom
                db.commit()
                flash("This configuration was enabled with Premium. Renew Premium before enabling it again; saved settings were preserved.", "error")
                return redirect(url_for("main.music_system", gid=gid))

            selected = []
            for raw_id in request.form.getlist("trigger_channels"):
                value = str(raw_id).strip()
                if value in valid_voice_ids and value not in selected:
                    selected.append(value)
            max_channels = 10 if premium_user else 1
            if len(selected) > max_channels:
                flash(f"Your plan allows up to {max_channels} trigger voice channel(s).", "error")
                return redirect(url_for("main.music_system", gid=gid))
            if channel_error:
                flash("Discord voice channels could not be verified. Your previous settings were kept.", "error")
                return redirect(url_for("main.music_system", gid=gid))

            try:
                max_members = max(1, min(99, int(request.form.get("max_members", "5"))))
            except (TypeError, ValueError):
                flash("Maximum members must be a number between 1 and 99.", "error")
                return redirect(url_for("main.music_system", gid=gid))

            enabled = "enabled" in request.form
            if enabled and not selected:
                flash("Select at least one trigger voice channel before enabling Join-to-Create.", "error")
                return redirect(url_for("main.music_system", gid=gid))

            music.update({
                "enabled": enabled,
                "trigger_channels": [
                    {"channel_id": channel_id, "max_members": max_members}
                    for channel_id in selected
                ],
                "max_members": max_members,
                "manager_id": int(actor["id"]),
                "premium_required": bool(premium_user and enabled),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            })
            music.setdefault("active_channels", [])
            custom["music_system"] = music
            config.custom_data = custom
            db.add(AuditLog(guild_id=gid, actor_id=int(actor["id"]), action="server.music_system.update", details="Join-to-Create configuration"))
            db.commit()
            flash("Music System settings saved for this server.", "success")
            return redirect(url_for("main.music_system", gid=gid))

    active_channels = []
    for item in music.get("active_channels", []):
        try:
            channel_id = int(item["channel_id"])
            owner_id = int(item["owner_id"])
        except (KeyError, TypeError, ValueError):
            continue
        active_channels.append({
            "channel_id": channel_id,
            "owner_id": owner_id,
            "channel_name": channel_names.get(str(channel_id), f"Deleted or unavailable channel {channel_id}"),
        })

    return render_template(
        "music_system.html",
        **base_context(
            guild=guild,
            channels=voice_channels,
            music_config=music,
            active_channels=active_channels,
            premium_user=premium_user,
            channel_error=channel_error,
        ),
    )


@bp.get("/admin")
def admin():
    # Admin access requires the Discord owner identity, not just a marketplace
    # email/password session. Send unauthenticated visitors directly through
    # Discord OAuth and restore /admin after the callback.
    if not logged_in():
        session["oauth_next"] = url_for("main.admin")
        return redirect(url_for("main.discord_login"))
    if int(current_user()["id"]) != OWNER_ID: abort(403)
    with SessionLocal() as db:
        users=db.query(User).count(); premium=db.query(PremiumUser).count(); accounts=db.query(EconomyAccount).count(); items=db.query(ShopItem).order_by(ShopItem.name).all(); balance=sum(x.balance for x in db.query(EconomyAccount).all())
    context = base_context(users=users,premium_count=premium,accounts=accounts,items=items,total_balance=balance)
    context["admin_guilds"] = [g for g in current_user().get("guilds", []) if manageable(g)]
    # Load the existing commerce models and controls into the same owner-only page.
    from .marketplace import _account, admin_dashboard_context
    context.update(admin_dashboard_context(_account()))
    with SessionLocal() as db:
        context["notification_count"] = db.query(AppNotification).count()
        context["recent_notifications"] = db.query(AppNotification).order_by(AppNotification.created_at.desc()).limit(20).all()
        context["admin_total_users"] = db.query(User).count()
        now_utc = datetime.now(timezone.utc)
        context["admin_premium_count"] = sum(
            1 for row in db.query(PremiumUser).all()
            if row.expires_at and ((row.expires_at.replace(tzinfo=timezone.utc) if row.expires_at.tzinfo is None else row.expires_at) > now_utc)
        )
        context["admin_free_count"] = max(0, context["admin_total_users"] - context["admin_premium_count"])
        context["support_requests"] = db.query(SupportRequest).order_by(SupportRequest.created_at.desc()).limit(100).all()
    return render_template("admin.html", **context)


@bp.post("/admin/theme")
def admin_theme_update():
    r = require_login()
    if r: return r
    if int(current_user()["id"]) != OWNER_ID: abort(403)
    if request.form.get("csrf") != csrf_token(): abort(400)

    selected = request.form.get("theme", "default").strip().lower()
    if selected not in SEASON_THEMES:
        abort(400, "Invalid seasonal theme.")

    with SessionLocal() as db:
        setting = db.get(SiteSetting, "seasonal_theme")
        if setting is None:
            setting = SiteSetting(key="seasonal_theme", value=selected)
            db.add(setting)
        else:
            setting.value = selected
        db.commit()
        db.refresh(setting)
        saved_theme = setting.value

        effects_enabled = "1" if request.form.get("season_effects_enabled") == "on" else "0"
        try:
            effects_intensity = str(max(1, min(3, int(request.form.get("season_effects_intensity", "2")))))
        except (TypeError, ValueError):
            abort(400, "Invalid seasonal effect intensity.")
        for key, value in (("season_effects_enabled", effects_enabled),
                           ("season_effects_intensity", effects_intensity)):
            effect_setting = db.get(SiteSetting, key)
            if effect_setting is None:
                db.add(SiteSetting(key=key, value=value))
            else:
                effect_setting.value = value
        db.commit()

    # Confirm the database stored exactly the selected, supported theme.
    if saved_theme != selected:
        log.error("Seasonal theme save mismatch: selected=%s saved=%s", selected, saved_theme)
        abort(500, "The seasonal theme could not be saved.")

    flash(f"{SEASON_THEMES[selected]['label']} is now active for all WoodsClub website visitors.", "success")
    return redirect(url_for("main.admin"))


@bp.get("/admin/notifications")
@bp.get("/admin/notifications/<audience>")
def admin_notifications(audience="all"):
    r = require_login()
    if r: return r
    if int(current_user()["id"]) != OWNER_ID: abort(403)
    if audience not in {"all", "premium", "free"}:
        abort(404)
    with SessionLocal() as db:
        total_users = db.query(User).count()
        notification_count = db.query(AppNotification).count()
        recent = db.query(AppNotification).order_by(AppNotification.created_at.desc()).limit(30).all()
        now_utc = datetime.now(timezone.utc)
        premium_count = sum(1 for row in db.query(PremiumUser).all() if row.expires_at and ((row.expires_at.replace(tzinfo=timezone.utc) if row.expires_at.tzinfo is None else row.expires_at) > now_utc))
        total_users = db.query(User).count()
        free_count = max(0, total_users - premium_count)
    return render_template(
        "admin_notifications.html",
        **base_context(
            audience=audience,
            total_users=total_users,
            notification_count=notification_count,
            premium_count=premium_count,
            free_count=free_count,
            recent=recent,
        ),
    )


@bp.post("/admin/notifications/send")
def admin_notifications_send():
    r = require_login()
    if r: return r
    if int(current_user()["id"]) != OWNER_ID: abort(403)
    if request.form.get("csrf") != csrf_token(): abort(400)

    audience = request.form.get("audience", "all")
    if audience not in {"all", "premium", "free"}:
        abort(400)

    title = request.form.get("title", "").strip()
    message = request.form.get("message", "").strip()
    action_url = request.form.get("action_url", "").strip()[:500] or None

    if not title or not message:
        flash("Notification title and message are required.", "error")
        return redirect(url_for("main.admin"))

    try:
        notification_id, recipients, pushed = create_notification(
            title=title,
            message=message,
            audience=audience,
            category="owner_announcement",
            created_by=int(current_user()["id"]),
            action_url=action_url,
        )
        flash(
            f"Notification #{notification_id} created for {recipients:,} eligible users. "
            f"{pushed:,} device push notifications sent via Firebase FCM. It is also available in the WoodsClub notification center.",
            "success",
        )
    except Exception:
        log.exception("Owner notification send failed")
        flash("The notification could not be sent. Check the server log.", "error")
    return redirect(url_for("main.admin"))


@bp.get("/admin/support")
def admin_support():
    r=require_login()
    if r:return r
    if int(current_user()["id"]) != OWNER_ID: abort(403)
    with SessionLocal() as db:
        requests_rows=db.query(SupportRequest).order_by(SupportRequest.created_at.desc()).limit(200).all()
    return render_template("admin_support.html", **base_context(requests_rows=requests_rows))


@bp.post("/admin/support/<int:request_id>")
def admin_support_update(request_id):
    r=require_login()
    if r:return r
    if int(current_user()["id"]) != OWNER_ID: abort(403)
    if request.form.get("csrf") != csrf_token(): abort(400)
    status_value=request.form.get("status","open")
    if status_value not in {"open","in-progress","resolved","closed"}:
        status_value="open"
    note=request.form.get("staff_note","").strip()[:5000]
    with SessionLocal() as db:
        row=db.get(SupportRequest, request_id)
        if not row: abort(404)
        row.status=status_value
        row.staff_note=note
        db.commit()
    flash("Support request updated.","success")
    return redirect(url_for("main.admin_support"))


@bp.post("/admin/shop")
def admin_shop_create():
    r=require_login()
    if r:return r
    if int(current_user()["id"]) != OWNER_ID: abort(403)
    if request.form.get("csrf") != csrf_token(): abort(400)
    name=request.form.get("name","").strip(); desc=request.form.get("description","").strip(); price=max(0,int(request.form.get("price","0"))); stock=int(request.form.get("stock","-1"))
    category=request.form.get("category","other").strip().lower()
    if category not in {"food","weapon","other"}: category="other"
    food_restore=max(0,min(100,int(request.form.get("food_restore","0") or 0))) if category=="food" else 0
    if not name: flash("Item name is required.","error")
    else:
        with SessionLocal() as db:
            if db.query(ShopItem).filter_by(name=name).first(): flash("An item with that name already exists.","error")
            else: db.add(ShopItem(name=name,description=desc,price=price,stock=stock,category=category,food_restore=food_restore)); db.commit(); flash("Global item created.","success")
    return redirect(url_for("main.admin"))


@bp.post("/admin/shop/<int:item_id>")
def admin_shop_edit(item_id):
    r=require_login()
    if r:return r
    if int(current_user()["id"]) != OWNER_ID: abort(403)
    if request.form.get("csrf") != csrf_token(): abort(400)
    with SessionLocal() as db:
        item=db.get(ShopItem,item_id)
        if not item: abort(404)
        item.name=request.form.get("name",item.name).strip() or item.name
        item.description=request.form.get("description",item.description).strip()
        item.price=max(0,int(request.form.get("price",item.price)))
        item.stock=int(request.form.get("stock",item.stock))
        category=request.form.get("category",item.category or "other").strip().lower()
        item.category=category if category in {"food","weapon","other"} else "other"
        item.food_restore=max(0,min(100,int(request.form.get("food_restore",item.food_restore or 0) or 0))) if item.category=="food" else 0
        db.commit()
    flash("Global item updated.","success"); return redirect(url_for("main.admin"))

@bp.post("/admin/premium/revoke/<int:user_id>")
def admin_premium_revoke(user_id):
    r=require_login()
    if r:return r
    if int(current_user()["id"]) != OWNER_ID: abort(403)
    if request.form.get("csrf") != csrf_token(): abort(400)
    with SessionLocal() as db:
        row=db.get(PremiumUser,user_id)
        if row: db.delete(row); db.commit()
    flash("Premium revoked.","success"); return redirect(url_for("main.admin"))

@bp.post("/admin/shop/<int:item_id>/delete")
def admin_shop_delete(item_id):
    r=require_login()
    if r:return r
    if int(current_user()["id"]) != OWNER_ID: abort(403)
    if request.form.get("csrf") != csrf_token(): abort(400)
    with SessionLocal() as db:
        item=db.get(ShopItem,item_id)
        if item: db.delete(item); db.commit()
    flash("Global item removed.","success"); return redirect(url_for("main.admin"))


@bp.post("/admin/premium")
def admin_premium():
    r=require_login()
    if r:return r
    if int(current_user()["id"]) != OWNER_ID: abort(403)
    if request.form.get("csrf") != csrf_token(): abort(400)
    uid=int(request.form.get("user_id","0")); days=max(1,int(request.form.get("days","30")))
    with SessionLocal() as db:
        row=db.get(PremiumUser,uid); start=max(row.expires_at,datetime.now(timezone.utc)) if row else datetime.now(timezone.utc)
        if row: row.expires_at=start+timedelta(days=days)
        else: db.add(PremiumUser(user_id=uid,expires_at=start+timedelta(days=days)))
        db.commit()
    flash("Premium updated.","success"); return redirect(url_for("main.admin"))


@bp.errorhandler(403)
def forbidden(e): return render_template("error.html",code=403,title="Access denied",message="You do not have permission to manage this area."),403

@bp.errorhandler(404)
def not_found(e): return render_template("error.html",code=404,title="Not found",message="That WoodsClub page does not exist."),404

@bp.errorhandler(500)
def server_error(e): return render_template("error.html",code=500,title="WoodsClub hit an error",message="The page could not be completed. Check the terminal log for the exact backend error."),500