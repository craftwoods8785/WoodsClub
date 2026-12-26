from datetime import datetime, timezone
from functools import wraps
import re
import secrets
from urllib.parse import urlencode

import requests
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from sqlalchemy import or_
from werkzeug.security import check_password_hash, generate_password_hash

from shared.config import (
    DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET, DISCORD_LINK_REDIRECT_URI,
    DISCORD_TOKEN, OWNER_ID,
)
from database.core import SessionLocal
from database.models import (
    EconomyAccount, User, WebsiteAccount, WebsiteDiscordLink,
    WebsiteOrder, WebsiteOrderEvent, WebsiteService, SiteSetting,
)

marketplace_bp = Blueprint("marketplace", __name__)
DISCORD_API = "https://discord.com/api/v10"
DISCORD_INVITE = "https://discord.gg/mXhtdxzkJ8"

SERVICES = [
    ("website-development", "Website Development", "Business websites, portfolios, stores and dashboards.", "WEB"),
    ("app-development", "Application Development", "Android apps and custom application development.", "APP"),
    ("discord-bot-development", "Discord Bot Development", "Custom Discord bots, automation and integrations.", "BOT"),
    ("minecraft-server", "Minecraft Server", "Server setup, hosting configuration and optimization.", "MC"),
    ("minecraft-plugin", "Minecraft Plugin Development", "Custom Paper, Spigot and compatible plugins.", "PLG"),
    ("minecraft-setup", "Minecraft Server Setups", "Complete server modes, configurations and ready-to-run setups.", "SET"),
    ("minecraft-development", "Minecraft Development", "Custom gameplay systems, mechanics and integrations.", "DEV"),
    ("discord-server-development", "Discord Server Development", "Complete Discord community design and configuration.", "DS"),
    ("other", "Other Services", "Have a different project? Tell us what you need.", "MORE"),
]
SERVICE_MAP = {item[0]: item for item in SERVICES}
ORDER_STATUSES = {
    "awaiting_discord_ticket": "Waiting for Discord Ticket",
    "ticket_created": "Ticket Created",
    "discussion": "Discussion",
    "payment_pending": "Payment Pending",
    "in_progress": "In Progress",
    "completed": "Completed",
    "cancelled": "Cancelled",
}


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def _account():
    account_id = session.get("website_account_id")
    if not account_id:
        return None
    with SessionLocal() as db:
        row = db.get(WebsiteAccount, int(account_id))
        if not row or not row.is_active:
            return None
        return row


def _context(account=None, **extra):
    with SessionLocal() as db:
        invite_row = db.get(SiteSetting, "marketplace_discord_invite")
        announcement_row = db.get(SiteSetting, "marketplace_announcement")
        invite = invite_row.value if invite_row and invite_row.value else DISCORD_INVITE
        announcement = announcement_row.value if announcement_row else ""
    context = dict(
        account=account, csrf=csrf_token(), services=SERVICES,
        discord_invite=invite, announcement=announcement,
        is_admin=_is_admin(account) if account else False,
    )
    context.update(extra)
    return context


def _ensure_services(db):
    if db.query(WebsiteService).count() == 0:
        for index, (slug, name, description, icon) in enumerate(SERVICES):
            db.add(WebsiteService(
                slug=slug, name=name, description=description,
                icon=icon, enabled=True, sort_order=index,
            ))
        db.commit()


def account_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        account = _account()
        if not account:
            return redirect(url_for("main.login", next=request.path))
        return view(account, *args, **kwargs)
    return wrapped


def _linked_discord_id(account_id):
    with SessionLocal() as db:
        link = db.query(WebsiteDiscordLink).filter_by(account_id=int(account_id)).first()
        return int(link.discord_user_id) if link else None


def _is_admin(account):
    discord_id = _linked_discord_id(account.id)
    return bool(discord_id and int(OWNER_ID or 0) and discord_id == int(OWNER_ID))


def admin_required(view):
    @wraps(view)
    @account_required
    def wrapped(account, *args, **kwargs):
        if not _is_admin(account):
            abort(403)
        return view(account, *args, **kwargs)
    return wrapped


@marketplace_bp.post("/auth/register")
def register_account():
    if request.form.get("csrf") != csrf_token():
        abort(400)
    username = request.form.get("username", "").strip()
    first_name = request.form.get("first_name", "").strip()
    last_name = request.form.get("last_name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    repeated = request.form.get("repeat_password", "")

    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", username):
        flash("Username must be 3–32 characters and use letters, numbers, dots, underscores or hyphens.", "error")
        return redirect(url_for("main.register"))
    if not first_name or not last_name or len(first_name) > 80 or len(last_name) > 80:
        flash("Enter your first and last name.", "error")
        return redirect(url_for("main.register"))
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254:
        flash("Enter a valid email address.", "error")
        return redirect(url_for("main.register"))
    if len(password) < 8:
        flash("Password must contain at least 8 characters.", "error")
        return redirect(url_for("main.register"))
    if password != repeated:
        flash("The passwords do not match.", "error")
        return redirect(url_for("main.register"))

    with SessionLocal() as db:
        duplicate = db.query(WebsiteAccount).filter(
            or_(WebsiteAccount.username.ilike(username), WebsiteAccount.email.ilike(email))
        ).first()
        if duplicate:
            flash("That username or email address is already registered.", "error")
            return redirect(url_for("main.register"))
        account = WebsiteAccount(
            username=username,
            first_name=first_name,
            last_name=last_name,
            email=email,
            password_hash=generate_password_hash(password, method="scrypt"),
        )
        db.add(account)
        db.commit()
        account_id = account.id

    session.clear()
    session["website_account_id"] = int(account_id)
    csrf_token()
    flash("Your WoodsClub account has been created.", "success")
    return redirect(url_for("marketplace.portal"))


@marketplace_bp.post("/auth/login")
def login_account():
    if request.form.get("csrf") != csrf_token():
        abort(400)
    identity = request.form.get("identity", "").strip()
    password = request.form.get("password", "")
    with SessionLocal() as db:
        account = db.query(WebsiteAccount).filter(
            or_(WebsiteAccount.username.ilike(identity), WebsiteAccount.email.ilike(identity.lower()))
        ).first()
        if not account or not account.is_active or not check_password_hash(account.password_hash, password):
            flash("Invalid username/email or password.", "error")
            return redirect(url_for("main.login"))
        account_id = account.id
    session.clear()
    session["website_account_id"] = int(account_id)
    csrf_token()
    return redirect(url_for("marketplace.portal"))


@marketplace_bp.get("/account/logout")
def account_logout():
    session.clear()
    return redirect(url_for("main.home"))


@marketplace_bp.get("/portal")
@account_required
def portal(account):
    with SessionLocal() as db:
        _ensure_services(db)
        orders = db.query(WebsiteOrder).filter_by(account_id=account.id).order_by(WebsiteOrder.created_at.desc()).limit(6).all()
        link = db.query(WebsiteDiscordLink).filter_by(account_id=account.id).first()
        service_rows = db.query(WebsiteService).filter_by(enabled=True).order_by(WebsiteService.sort_order.asc()).all()
        visible_services = [(x.slug, x.name, x.description, x.icon) for x in service_rows]
    return render_template("marketplace_portal.html", **_context(
        account, orders=orders, order_statuses=ORDER_STATUSES, discord_link=link,
        services=visible_services,
    ))


@marketplace_bp.get("/orders")
@account_required
def my_orders(account):
    with SessionLocal() as db:
        orders = db.query(WebsiteOrder).filter_by(account_id=account.id).order_by(WebsiteOrder.created_at.desc()).all()
    return render_template("marketplace_orders.html", **_context(account, orders=orders, order_statuses=ORDER_STATUSES))


@marketplace_bp.route("/orders/new/<slug>", methods=["GET", "POST"])
@account_required
def create_order(account, slug):
    with SessionLocal() as db:
        _ensure_services(db)
        service_row = db.get(WebsiteService, slug)
        if not service_row or not service_row.enabled:
            abort(404)
        service = (service_row.slug, service_row.name, service_row.description, service_row.icon)
    if request.method == "POST":
        if request.form.get("csrf") != csrf_token():
            abort(400)
        project_title = request.form.get("project_title", "").strip()[:160]
        platform = request.form.get("platform", "").strip()[:120]
        version = request.form.get("version", "").strip()[:80]
        budget = request.form.get("budget", "").strip()[:80]
        requirements = request.form.get("requirements", "").strip()[:8000]
        if not project_title or not requirements:
            flash("Project title and requirements are required.", "error")
            return redirect(url_for("marketplace.create_order", slug=slug))
        order_id = "WC-" + secrets.token_hex(4).upper()
        payload = {
            "project_title": project_title,
            "platform": platform,
            "version": version,
            "budget": budget,
            "requirements": requirements,
        }
        with SessionLocal() as db:
            db.add(WebsiteOrder(
                id=order_id, account_id=account.id, service_slug=slug,
                service_name=service[1], requirements=payload,
                status="awaiting_discord_ticket",
            ))
            db.add(WebsiteOrderEvent(
                order_id=order_id, actor_account_id=account.id,
                status="awaiting_discord_ticket",
                note="Order submitted on the WoodsClub website.",
            ))
            db.commit()
        return redirect(url_for("marketplace.order_detail", order_id=order_id))

    return render_template("marketplace_order_form.html", **_context(account, service=service))


@marketplace_bp.get("/orders/<order_id>")
@account_required
def order_detail(account, order_id):
    with SessionLocal() as db:
        order = db.get(WebsiteOrder, order_id)
        if not order:
            abort(404)
        if order.account_id != account.id and not _is_admin(account):
            abort(403)
        events = db.query(WebsiteOrderEvent).filter_by(order_id=order_id).order_by(WebsiteOrderEvent.created_at.asc()).all()
        discord_link = db.query(WebsiteDiscordLink).filter_by(account_id=account.id).first()
    return render_template("marketplace_order_detail.html", **_context(
        account, order=order, events=events, order_statuses=ORDER_STATUSES,
        discord_link=discord_link,
    ))


@marketplace_bp.get("/bot-dashboard")
@account_required
def bot_dashboard(account):
    with SessionLocal() as db:
        link = db.query(WebsiteDiscordLink).filter_by(account_id=account.id).first()
    if link:
        session["discord_user"] = {
            "id": int(link.discord_user_id),
            "username": link.display_name or link.discord_username,
            "avatar": link.avatar,
            "guilds": link.guilds or [],
        }
        return redirect(url_for("main.dashboard"))
    return render_template("marketplace_bot_dashboard.html", **_context(account))


@marketplace_bp.get("/account/discord/connect")
@account_required
def discord_connect(account):
    if not DISCORD_CLIENT_ID or not DISCORD_CLIENT_SECRET:
        flash("Discord connection is not configured yet. The site owner must add Discord OAuth credentials.", "error")
        return redirect(url_for("marketplace.bot_dashboard"))
    state = secrets.token_urlsafe(32)
    session["discord_link_state"] = state
    session["discord_link_account_id"] = int(account.id)
    params = {
        "client_id": DISCORD_CLIENT_ID,
        "redirect_uri": DISCORD_LINK_REDIRECT_URI,
        "response_type": "code",
        "scope": "identify guilds",
        "state": state,
    }
    return redirect("https://discord.com/oauth2/authorize?" + urlencode(params))


@marketplace_bp.get("/account/discord/callback")
def discord_connect_callback():
    state = request.args.get("state")
    expected = session.pop("discord_link_state", None)
    account_id = session.get("discord_link_account_id")
    if not state or state != expected or not account_id:
        abort(400, "Invalid Discord connection state.")
    code = request.args.get("code")
    if not code:
        abort(400, "Discord authorization was cancelled or did not return a code.")
    token_response = requests.post("https://discord.com/api/oauth2/token", data={
        "client_id": DISCORD_CLIENT_ID,
        "client_secret": DISCORD_CLIENT_SECRET,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": DISCORD_LINK_REDIRECT_URI,
    }, timeout=15)
    if not token_response.ok:
        abort(502, "Discord authorization failed.")
    access_token = token_response.json().get("access_token")
    headers = {"Authorization": f"Bearer {access_token}"}
    me_response = requests.get(DISCORD_API + "/users/@me", headers=headers, timeout=15)
    guilds_response = requests.get(DISCORD_API + "/users/@me/guilds", headers=headers, timeout=15)
    if not me_response.ok or not guilds_response.ok:
        abort(502, "Discord profile or server permissions could not be loaded.")
    user = me_response.json()
    guilds = guilds_response.json()
    discord_id = int(user["id"])
    display_name = user.get("global_name") or user.get("username") or "Discord User"
    avatar = user.get("avatar")

    with SessionLocal() as db:
        account = db.get(WebsiteAccount, int(account_id))
        if not account:
            abort(401)
        by_discord = db.get(WebsiteDiscordLink, discord_id)
        by_account = db.query(WebsiteDiscordLink).filter_by(account_id=int(account_id)).first()
        if by_discord and by_discord.account_id != int(account_id):
            flash("That Discord account is already linked to another WoodsClub account.", "error")
            return redirect(url_for("marketplace.bot_dashboard"))
        if by_account and by_account.discord_user_id != discord_id:
            flash("Unlink your currently connected Discord account before linking another one.", "error")
            return redirect(url_for("marketplace.bot_dashboard"))

        link = by_discord or WebsiteDiscordLink(
            discord_user_id=discord_id,
            account_id=int(account_id),
            discord_username=user.get("username") or display_name,
            display_name=display_name,
            avatar=avatar,
            guilds=guilds,
        )
        link.account_id = int(account_id)
        link.discord_username = user.get("username") or display_name
        link.display_name = display_name
        link.avatar = avatar
        link.guilds = guilds
        link.linked_at = datetime.now(timezone.utc)
        db.add(link)

        legacy_user = db.get(User, discord_id)
        if legacy_user:
            legacy_user.username = display_name
            legacy_user.discord_username = user.get("username")
            legacy_user.avatar = avatar
            legacy_user.profile_fetched_at = datetime.now(timezone.utc)
        else:
            db.add(User(
                id=discord_id, username=display_name,
                discord_username=user.get("username"), avatar=avatar,
                profile_fetched_at=datetime.now(timezone.utc),
            ))
        if not db.get(EconomyAccount, discord_id):
            db.add(EconomyAccount(user_id=discord_id, balance=0, bank=0))
        db.commit()

    session["website_account_id"] = int(account_id)
    session["discord_user"] = {
        "id": discord_id, "username": display_name, "avatar": avatar, "guilds": guilds,
    }
    session.pop("discord_link_account_id", None)
    flash("Discord connected. Your eligible servers are ready to manage.", "success")
    return redirect(url_for("main.dashboard"))


@marketplace_bp.get("/admin/marketplace")
@admin_required
def marketplace_admin(account):
    with SessionLocal() as db:
        _ensure_services(db)
        orders = db.query(WebsiteOrder).order_by(WebsiteOrder.created_at.desc()).limit(200).all()
        accounts = db.query(WebsiteAccount).order_by(WebsiteAccount.created_at.desc()).limit(100).all()
        services = db.query(WebsiteService).order_by(WebsiteService.sort_order.asc()).all()
        invite_setting = db.get(SiteSetting, "marketplace_discord_invite")
        announcement_setting = db.get(SiteSetting, "marketplace_announcement")
        site_settings = {
            "discord_invite": invite_setting.value if invite_setting and invite_setting.value else DISCORD_INVITE,
            "announcement": announcement_setting.value if announcement_setting else "",
        }
        account_count = db.query(WebsiteAccount).count()
        pending_count = db.query(WebsiteOrder).filter(WebsiteOrder.status.in_([
            "awaiting_discord_ticket", "ticket_created", "discussion", "payment_pending"
        ])).count()
    return render_template("marketplace_admin.html", **_context(
        account, orders=orders, order_statuses=ORDER_STATUSES,
        account_count=account_count, pending_count=pending_count,
        accounts=accounts, service_rows=services, site_settings=site_settings,
    ))


@marketplace_bp.post("/admin/marketplace/orders/<order_id>")
@admin_required
def update_marketplace_order(account, order_id):
    if request.form.get("csrf") != csrf_token():
        abort(400)
    status = request.form.get("status", "")
    if status not in ORDER_STATUSES:
        abort(400)
    note = request.form.get("note", "").strip()[:2000]
    with SessionLocal() as db:
        order = db.get(WebsiteOrder, order_id)
        if not order:
            abort(404)
        order.status = status
        order.updated_at = datetime.now(timezone.utc)
        db.add(WebsiteOrderEvent(
            order_id=order_id, actor_account_id=account.id,
            status=status, note=note,
        ))
        db.commit()
    flash(f"Order {order_id} updated.", "success")
    return redirect(url_for("marketplace.marketplace_admin"))



@marketplace_bp.post("/admin/marketplace/users/<int:account_id>/toggle")
@admin_required
def toggle_marketplace_user(account, account_id):
    if request.form.get("csrf") != csrf_token():
        abort(400)
    if int(account.id) == int(account_id):
        flash("You cannot suspend your own administrator account.", "error")
        return redirect(url_for("marketplace.marketplace_admin"))
    with SessionLocal() as db:
        target = db.get(WebsiteAccount, int(account_id))
        if not target:
            abort(404)
        target.is_active = not bool(target.is_active)
        db.commit()
        state = "restored" if target.is_active else "suspended"
    flash(f"Customer account #{account_id} {state}.", "success")
    return redirect(url_for("marketplace.marketplace_admin"))


@marketplace_bp.post("/admin/marketplace/services/<slug>")
@admin_required
def update_marketplace_service(account, slug):
    if request.form.get("csrf") != csrf_token():
        abort(400)
    with SessionLocal() as db:
        service = db.get(WebsiteService, slug)
        if not service:
            abort(404)
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()
        icon = request.form.get("icon", "").strip()
        if not name or len(name) > 120:
            flash("Service name is required and must be under 120 characters.", "error")
            return redirect(url_for("marketplace.marketplace_admin"))
        service.name = name
        service.description = description[:500]
        service.icon = (icon or "MORE")[:20]
        service.enabled = request.form.get("enabled") == "on"
        db.commit()
    flash(f"{service.name} settings saved.", "success")
    return redirect(url_for("marketplace.marketplace_admin"))


@marketplace_bp.post("/admin/marketplace/settings")
@admin_required
def update_marketplace_settings(account):
    if request.form.get("csrf") != csrf_token():
        abort(400)
    invite = request.form.get("discord_invite", "").strip()[:120]
    announcement = request.form.get("announcement", "").strip()[:120]
    if invite and not (invite.startswith("https://discord.gg/") or invite.startswith("https://discord.com/invite/")):
        flash("Enter a valid HTTPS Discord invite URL.", "error")
        return redirect(url_for("marketplace.marketplace_admin"))
    with SessionLocal() as db:
        for key, value in (
            ("marketplace_discord_invite", invite or DISCORD_INVITE),
            ("marketplace_announcement", announcement),
        ):
            row = db.get(SiteSetting, key)
            if row:
                row.value = value
            else:
                db.add(SiteSetting(key=key, value=value))
        db.commit()
    flash("Marketplace website settings saved.", "success")
    return redirect(url_for("marketplace.marketplace_admin"))
