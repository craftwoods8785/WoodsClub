from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import base64
from io import BytesIO
from PIL import Image, ImageOps
from functools import wraps
import re
import secrets
from urllib.parse import urlencode

import requests
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from sqlalchemy import inspect, or_, text
from werkzeug.security import check_password_hash, generate_password_hash

from shared.config import (
    DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET, DISCORD_LINK_REDIRECT_URI,
    DISCORD_REDIRECT_URI, DISCORD_TOKEN, OWNER_ID,
)
from itsdangerous import URLSafeTimedSerializer
from database.core import SessionLocal
from database.models import (
    EconomyAccount, User, WebsiteAccount, WebsiteDiscordLink,
    WebsiteOrder, WebsiteOrderEvent, WebsiteService, SiteSetting,
    WebsitePackage, SeasonalSale, PremiumUser,
)

marketplace_bp = Blueprint("marketplace", __name__)
DISCORD_API = "https://discord.com/api/v10"
DISCORD_INVITE = "https://discord.gg/D6djCjvX5H"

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
    "accepted": "Accepted",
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
        rows = db.query(SiteSetting).filter(SiteSetting.key.in_([
            "marketplace_discord_invite", "marketplace_announcement",
            "marketplace_logo_url", "marketplace_favicon_url",
            "theme_bg", "theme_panel", "theme_accent", "theme_accent2",
            "theme_text", "theme_muted", "theme_name",
        ])).all()
        settings = {row.key: row.value for row in rows}
        invite = settings.get("marketplace_discord_invite") or DISCORD_INVITE
        if invite.rstrip("/") == "https://discord.gg/mXhtdxzkJ8":
            invite = DISCORD_INVITE
        announcement = settings.get("marketplace_announcement", "")
    context = dict(
        account=account, csrf=csrf_token(), services=SERVICES,
        discord_invite=invite, announcement=announcement,
        brand_logo=settings.get("marketplace_logo_url", ""),
        brand_favicon=settings.get("marketplace_favicon_url", ""),
        theme={
            "bg": settings.get("theme_bg", "#07080d"),
            "panel": settings.get("theme_panel", "#11131b"),
            "accent": settings.get("theme_accent", "#d4af37"),
            "accent2": settings.get("theme_accent2", "#f2d77a"),
            "text": settings.get("theme_text", "#f4f3ef"),
            "muted": settings.get("theme_muted", "#a3a5b1"),
            "name": settings.get("theme_name", "Luxury Gold"),
        },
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



PACKAGE_STARTERS = {
    "website-development": [("Landing Page", "Single-page responsive landing page", 299), ("Basic Website", "Compact multi-section website", 599), ("Business Website", "Business website with core pages", 999), ("Premium Website", "Polished multi-page website", 1499), ("Advanced / Custom", "Larger custom website scope", 2499)],
    "app-development": [("Basic App", "Small Android application", 499), ("Standard App", "App with multiple screens", 999), ("Advanced App", "Advanced features and integrations", 1999)],
    "discord-bot-development": [("Basic Bot", "Simple commands and responses", 199), ("Moderation Bot", "Moderation and server utilities", 399), ("Advanced Bot", "Advanced commands and integrations", 699), ("Custom Bot", "Custom bot functionality", 999), ("Large Custom Project", "Large multi-system bot", 1999)],
    "minecraft-plugin": [("Small Plugin", "Focused lightweight plugin", 149), ("Basic Plugin", "Core custom plugin features", 299), ("Advanced Plugin", "Multiple mechanics and configuration", 599), ("Custom Plugin", "Custom plugin development", 999), ("Large Plugin", "Large or complex plugin", 1499)],
    "minecraft-server": [("Basic Setup", "Essential server configuration", 199), ("Plugin Setup", "Install and configure plugins", 399), ("Custom Setup", "Custom server configuration", 699), ("Complete Setup", "Full server setup and polish", 999)],
    "minecraft-setup": [("Basic Setup", "Essential setup and configuration", 199), ("Plugin Setup", "Install and configure plugins", 399), ("Custom Setup", "Custom mode and configuration", 699), ("Complete Setup", "Complete ready-to-run setup", 999)],
    "minecraft-development": [("Small Feature", "One focused gameplay feature", 299), ("Advanced Feature", "More involved gameplay system", 699), ("Custom Development", "Custom mechanics and integrations", 999)],
    "discord-server-development": [("Basic Setup", "Basic channels and roles", 99), ("Professional Setup", "Organized community structure", 249), ("Advanced Setup", "Advanced roles, automation and layout", 499)],
}
def _ensure_packages(db):
    # Safe additive migration for existing PostgreSQL deployments.
    # Commit the DDL explicitly: PostgreSQL rolls schema changes back when the
    # surrounding request session closes without a commit.
    if db.bind.dialect.name == "postgresql":
        db.execute(text("ALTER TABLE website_packages ADD COLUMN IF NOT EXISTS billing_period VARCHAR(20) NOT NULL DEFAULT 'one_time'"))
        db.commit()
    elif db.bind.dialect.name == "sqlite":
        columns = {column["name"] for column in inspect(db.bind).get_columns("website_packages")}
        if "billing_period" not in columns:
            db.execute(text("ALTER TABLE website_packages ADD COLUMN billing_period VARCHAR(20) NOT NULL DEFAULT 'one_time'"))
            db.commit()
    if db.query(WebsitePackage).count():
        return
    for slug, entries in PACKAGE_STARTERS.items():
        for index, (name, description, price) in enumerate(entries):
            db.add(WebsitePackage(service_slug=slug, name=name, description=description,
                price=Decimal(str(price)), enabled=True, sort_order=index,
                badge="Best Value" if name in {"Business Website", "Moderation Bot", "Advanced Plugin"} else ""))
    db.commit()


def _active_sale(db, slug, package):
    now = datetime.now(timezone.utc)
    price = Decimal(str(package.price))
    matches = []
    for sale in db.query(SeasonalSale).filter_by(enabled=True).all():
        if sale.starts_at and sale.starts_at > now:
            continue
        if sale.ends_at and sale.ends_at < now:
            continue
        if sale.service_slugs and slug not in sale.service_slugs:
            continue
        if sale.package_ids and int(package.id) not in [int(x) for x in sale.package_ids]:
            continue
        value = Decimal(str(sale.discount_value))
        amount = price * value / Decimal("100") if sale.discount_type == "percent" else value
        matches.append((min(price, max(Decimal("0"), amount)), sale))
    return max(matches, key=lambda item: item[0], default=(Decimal("0"), None))[1]


def _price_quote(db, slug, package):
    sale = _active_sale(db, slug, package)
    original = Decimal(str(package.price)).quantize(Decimal("0.01"))
    discount = Decimal("0.00")
    if sale:
        amount = Decimal(str(sale.discount_value))
        discount = original * amount / Decimal("100") if sale.discount_type == "percent" else amount
        discount = min(original, max(Decimal("0.00"), discount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {"original": original, "discount": discount, "final": original - discount, "sale": sale}

def _safe_next(value, fallback):
    if isinstance(value, str) and value.startswith("/") and not value.startswith("//"):
        return value
    return fallback


def account_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        account = _account()
        if not account:
            return redirect(url_for("main.login", next=request.full_path.rstrip("?")) )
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
    submitted_csrf = request.form.get("csrf", "")
    expected_csrf = csrf_token()
    if not submitted_csrf or not secrets.compare_digest(submitted_csrf, expected_csrf):
        session.pop("csrf", None)
        flash("Your registration page expired or was refreshed. Please submit the form again.", "error")
        return redirect(url_for("main.register"))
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
    return redirect(_safe_next(request.form.get("next"), url_for("marketplace.portal")))


@marketplace_bp.post("/auth/login")
def login_account():
    submitted_csrf = request.form.get("csrf", "")
    expected_csrf = csrf_token()
    if not submitted_csrf or not secrets.compare_digest(submitted_csrf, expected_csrf):
        session.pop("csrf", None)
        flash("Your login page expired or was refreshed. Please enter your details again.", "error")
        return redirect(url_for("main.login"))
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
    return redirect(_safe_next(request.form.get("next"), url_for("marketplace.portal")))


@marketplace_bp.get("/account/logout")
def account_logout():
    session.clear()
    return redirect(url_for("main.home"))


@marketplace_bp.route("/account/profile", methods=["GET", "POST"])
@account_required
def account_profile(account):
    if request.method == "POST":
        if request.form.get("csrf") != csrf_token():
            abort(400)
        username = request.form.get("username", "").strip()
        first_name = request.form.get("first_name", "").strip()
        last_name = request.form.get("last_name", "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", username):
            flash("Username must be 3–32 characters and use letters, numbers, dots, underscores or hyphens.", "error")
            return redirect(url_for("marketplace.account_profile"))
        if not first_name or not last_name or len(first_name) > 80 or len(last_name) > 80:
            flash("Enter a first and last name (maximum 80 characters each).", "error")
            return redirect(url_for("marketplace.account_profile"))
        with SessionLocal() as db:
            duplicate = db.query(WebsiteAccount).filter(
                WebsiteAccount.username.ilike(username),
                WebsiteAccount.id != int(account.id),
            ).first()
            if duplicate:
                flash("That username is already in use.", "error")
                return redirect(url_for("marketplace.account_profile"))
            saved = db.get(WebsiteAccount, int(account.id))
            if not saved or not saved.is_active:
                abort(401)
            saved.username = username
            saved.first_name = first_name
            saved.last_name = last_name
            db.commit()
        flash("Your profile details have been updated.", "success")
        return redirect(url_for("marketplace.account_profile"))

    with SessionLocal() as db:
        link = db.query(WebsiteDiscordLink).filter_by(account_id=int(account.id)).first()
        premium_row = db.get(PremiumUser, int(link.discord_user_id)) if link else None
        now = datetime.now(timezone.utc)
        premium_active = False
        if premium_row and premium_row.expires_at:
            expires_at = premium_row.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            else:
                expires_at = expires_at.astimezone(timezone.utc)
            premium_active = expires_at > now
        order_count = db.query(WebsiteOrder).filter_by(account_id=int(account.id)).count()
    return render_template(
        "marketplace_profile.html",
        **_context(account, discord_link=link, premium_row=premium_row,
                   premium_active=premium_active, order_count=order_count),
    )


@marketplace_bp.post("/account/password")
@account_required
def account_change_password(account):
    if request.form.get("csrf") != csrf_token():
        abort(400)
    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    repeated = request.form.get("repeat_password", "")
    with SessionLocal() as db:
        saved = db.get(WebsiteAccount, int(account.id))
        if not saved or not check_password_hash(saved.password_hash, current_password):
            flash("Your current password is incorrect.", "error")
            return redirect(url_for("marketplace.account_profile"))
        if len(new_password) < 8:
            flash("Your new password must contain at least 8 characters.", "error")
            return redirect(url_for("marketplace.account_profile"))
        if new_password != repeated:
            flash("The new passwords do not match.", "error")
            return redirect(url_for("marketplace.account_profile"))
        saved.password_hash = generate_password_hash(new_password, method="scrypt")
        db.commit()
    flash("Your password has been changed successfully.", "success")
    return redirect(url_for("marketplace.account_profile"))


@marketplace_bp.post("/account/discord/unlink")
@account_required
def discord_unlink(account):
    if request.form.get("csrf") != csrf_token():
        abort(400)
    with SessionLocal() as db:
        link = db.query(WebsiteDiscordLink).filter_by(account_id=int(account.id)).first()
        if not link:
            flash("No Discord account is currently linked.", "info")
            return redirect(url_for("marketplace.account_profile"))
        linked_id = int(link.discord_user_id)
        db.delete(link)
        db.commit()
    active_user = session.get("discord_user")
    if active_user and str(active_user.get("id")) == str(linked_id):
        session.pop("discord_user", None)
    flash("Discord has been unlinked. Your WoodsClub website account and orders are unchanged.", "success")
    return redirect(url_for("marketplace.account_profile"))


@marketplace_bp.get("/portal")
@account_required
def portal(account):
    with SessionLocal() as db:
        _ensure_services(db)
        _ensure_packages(db)
        orders = db.query(WebsiteOrder).filter_by(account_id=account.id).order_by(WebsiteOrder.created_at.desc()).limit(6).all()
        link = db.query(WebsiteDiscordLink).filter_by(account_id=account.id).first()
        service_rows = db.query(WebsiteService).filter_by(enabled=True).order_by(WebsiteService.sort_order.asc()).all()
        visible_services = []
        for x in service_rows:
            row = db.get(SiteSetting, "service_branding:" + x.slug)
            try: brand = json.loads(row.value) if row and row.value else {}
            except (TypeError, ValueError): brand = {}
            visible_services.append((x.slug, x.name, x.description, x.icon, brand.get("logo_url", ""), brand.get("animation", "lift")))
        now = datetime.now(timezone.utc)
        active_sales = [sale for sale in db.query(SeasonalSale).filter_by(enabled=True).all()
            if (not sale.starts_at or sale.starts_at <= now) and (not sale.ends_at or sale.ends_at >= now)]
    return render_template("marketplace_portal.html", **_context(
        account, orders=orders, order_statuses=ORDER_STATUSES, discord_link=link,
        services=visible_services, active_sales=active_sales,
    ))


@marketplace_bp.get("/orders")
@account_required
def my_orders(account):
    with SessionLocal() as db:
        orders = db.query(WebsiteOrder).filter_by(account_id=account.id).order_by(WebsiteOrder.created_at.desc()).all()
    return render_template("marketplace_orders.html", **_context(account, orders=orders, order_statuses=ORDER_STATUSES))


@marketplace_bp.get("/services")
def services_catalogue():
    account = _account()
    with SessionLocal() as db:
        _ensure_services(db)
        _ensure_packages(db)
        rows = db.query(WebsiteService).filter_by(enabled=True).order_by(
            WebsiteService.sort_order.asc(), WebsiteService.name.asc()
        ).all()
        service_cards = []
        for service in rows:
            package = db.query(WebsitePackage).filter_by(
                service_slug=service.slug, enabled=True
            ).order_by(WebsitePackage.price.asc(), WebsitePackage.sort_order.asc()).first()
            quote = _price_quote(db, service.slug, package) if package else None
            service_cards.append({"service": service, "package": package, "quote": quote})
    return render_template(
        "marketplace_services.html",
        **_context(account, service_cards=service_cards),
    )


@marketplace_bp.get("/service/<slug>")
def service_detail(account=None, slug=None):
    account = _account();
    with SessionLocal() as db:
        _ensure_services(db)
        _ensure_packages(db)
        service = db.get(WebsiteService, slug)
        if not service or not service.enabled:
            abort(404)
        packages = db.query(WebsitePackage).filter_by(service_slug=slug, enabled=True).order_by(WebsitePackage.sort_order.asc(), WebsitePackage.id.asc()).all()
        quotes = {package.id: _price_quote(db, slug, package) for package in packages}
    from .service_content import SERVICE_DETAIL_CONTENT
    detail = SERVICE_DETAIL_CONTENT.get(slug, SERVICE_DETAIL_CONTENT["other"])
    return render_template(
        "marketplace_service_detail.html",
        **_context(account, service=service, packages=packages, quotes=quotes, detail=detail),
    )


@marketplace_bp.get("/services/<slug>")
def service_pricing(account=None, slug=None):
    account = _account();
    with SessionLocal() as db:
        _ensure_services(db)
        _ensure_packages(db)
        service = db.get(WebsiteService, slug)
        if not service or not service.enabled: abort(404)
        packages = db.query(WebsitePackage).filter_by(service_slug=slug, enabled=True).order_by(WebsitePackage.sort_order.asc(), WebsitePackage.id.asc()).all()
        quotes = {p.id: _price_quote(db, slug, p) for p in packages}
    return render_template("marketplace_pricing.html", **_context(account, service=service, packages=packages, quotes=quotes))


@marketplace_bp.get("/packages/<int:package_id>")
def package_detail(account=None, package_id=None):
    account = _account();
    with SessionLocal() as db:
        _ensure_packages(db)
        package = db.get(WebsitePackage, package_id)
        if not package or not package.enabled:
            abort(404)
        service = db.get(WebsiteService, package.service_slug)
        if not service or not service.enabled:
            abort(404)
        quote = _price_quote(db, service.slug, package)
    return render_template(
        "marketplace_package_detail.html",
        **_context(account, service=service, package=package, quote=quote),
    )


@marketplace_bp.route("/orders/new/<slug>", methods=["GET", "POST"])
@account_required
def create_order(account, slug):
    package_id = request.values.get("package_id", type=int)
    with SessionLocal() as db:
        _ensure_services(db)
        _ensure_packages(db)
        service_row = db.get(WebsiteService, slug)
        if not service_row or not service_row.enabled:
            abort(404)
        service = (service_row.slug, service_row.name, service_row.description, service_row.icon)
        package = db.get(WebsitePackage, package_id) if package_id else None
        if package and (package.service_slug != slug or not package.enabled):
            abort(404)
        if not package and slug != "other":
            return redirect(url_for("marketplace.service_pricing", slug=slug))
        quote = _price_quote(db, slug, package) if package else None
        discord_link = db.query(WebsiteDiscordLink).filter_by(account_id=int(account.id)).first()

    if request.method == "POST":
        if request.form.get("csrf") != csrf_token():
            abort(400)
        if not discord_link:
            flash("Connect your Discord account before placing an order. This lets WoodsClub create your private ticket securely.", "error")
            return redirect(url_for("marketplace.discord_connect"))

        project_title = request.form.get("project_title", "").strip()[:160]
        project_details = request.form.get("requirements", "").strip()[:4000]
        payment_method = request.form.get("payment_method", "").strip()[:80]
        phone_number = request.form.get("phone_number", "").strip()[:40]
        digits = re.sub(r"\D", "", phone_number)
        answers = {}
        question_sets = {
            "website-development": ["website_type", "pages", "design_style", "domain_hosting", "reference_links"],
            "app-development": ["app_type", "target_platform", "core_features", "design_reference"],
            "discord-bot-development": ["bot_purpose", "bot_features", "server_size", "hosting_needed"],
            "minecraft-server": ["minecraft_edition", "minecraft_version", "server_host", "player_capacity", "server_type"],
            "minecraft-plugin": ["minecraft_version", "server_software", "plugin_features"],
            "minecraft-setup": ["minecraft_version", "server_software", "game_mode", "player_capacity"],
            "minecraft-development": ["minecraft_version", "server_software", "mechanic_details"],
            "discord-server-development": ["community_type", "member_count", "server_features"],
            "other": ["target_platform", "project_type"],
        }
        labels = {
            "website_type":"Website type", "pages":"Required pages", "design_style":"Design style",
            "domain_hosting":"Domain / hosting requirements", "reference_links":"Reference websites",
            "app_type":"Application type", "target_platform":"Target platform", "core_features":"Core features",
            "design_reference":"Design references", "bot_purpose":"Bot purpose", "bot_features":"Required bot features",
            "server_size":"Expected server size", "hosting_needed":"Hosting needed",
            "minecraft_edition":"Minecraft edition", "minecraft_version":"Minecraft version",
            "server_host":"Server host", "player_capacity":"Expected players", "server_type":"Server type",
            "server_software":"Server software", "plugin_features":"Plugin features",
            "game_mode":"Game mode", "mechanic_details":"Mechanic details",
            "community_type":"Community type", "member_count":"Expected members", "server_features":"Server features",
            "project_type":"Project type",
        }
        for key in question_sets.get(slug, []):
            value = request.form.get(key, "").strip()[:1000]
            if value: answers[labels[key]] = value
        if not project_title or not project_details or not payment_method or len(digits) < 7:
            flash("Complete the project name, project details, payment method and a valid phone number.", "error")
            return redirect(url_for("marketplace.create_order", slug=slug, package_id=package_id))
        order_id = "WC-" + secrets.token_hex(4).upper()
        payload = {
            "project_title": project_title, "service_answers": answers,
            "requirements": project_details, "payment_method": payment_method,
            "phone_number": phone_number, "discord_username": discord_link.discord_username,
            "verified_discord_user_id": str(discord_link.discord_user_id),
        }
        if package and quote:
            payload["package"] = {
                "id": package.id, "name": package.name, "billing_period": package.billing_period,
                "original_price": str(quote["original"]), "discount_amount": str(quote["discount"]),
                "final_price": str(quote["final"]), "currency": "INR",
                "sale_name": quote["sale"].name if quote["sale"] else "",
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
                note="Order submitted on WoodsClub. Waiting for the verified customer to join the WoodsClub Discord server.",
            ))
            db.commit()
        return redirect(url_for("marketplace.order_detail", order_id=order_id))

    return render_template(
        "marketplace_order_form.html",
        **_context(account, service=service, package=package, quote=quote, discord_link=discord_link),
    )


@marketplace_bp.get("/orders/<order_id>")
@account_required
def order_detail(account, order_id):
    account_is_admin = _is_admin(account)
    with SessionLocal() as db:
        order = db.get(WebsiteOrder, order_id)
        if not order:
            abort(404)
        if order.account_id != account.id and not account_is_admin:
            abort(403)
        events = db.query(WebsiteOrderEvent).filter_by(order_id=order_id).order_by(WebsiteOrderEvent.created_at.asc()).all()
        discord_link = db.query(WebsiteDiscordLink).filter_by(account_id=int(order.account_id)).first()
    return render_template(
        "marketplace_order_detail.html",
        **_context(
            account, order=order, events=events, order_statuses=ORDER_STATUSES,
            discord_link=discord_link,
        ),
    )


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
        }
        return redirect(url_for("main.dashboard"))
    return render_template("marketplace_bot_dashboard.html", **_context(account))


@marketplace_bp.get("/account/discord/connect")
@account_required
def discord_connect(account):
    if not DISCORD_CLIENT_ID or not DISCORD_CLIENT_SECRET:
        flash("Discord connection is not configured yet. The site owner must add Discord OAuth credentials.", "error")
        return redirect(url_for("marketplace.bot_dashboard"))
    # Use the same signed state and callback as the main Discord login.
    # The account id is protected by the signature and expires after 10 minutes.
    serializer = URLSafeTimedSerializer(DISCORD_CLIENT_SECRET, salt="woodsclub-discord-oauth-v2")
    return_to = request.args.get("next", "/account/profile")
    if not isinstance(return_to, str) or not return_to.startswith("/") or return_to.startswith("//"):
        return_to = ""
    state = serializer.dumps({
        "flow": "link",
        "account_id": int(account.id),
        "next": return_to,
        "nonce": secrets.token_urlsafe(32),
    })
    params = {
        "client_id": DISCORD_CLIENT_ID,
        "redirect_uri": DISCORD_REDIRECT_URI,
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
        "id": discord_id, "username": display_name, "avatar": avatar,
    }
    session.pop("discord_link_account_id", None)
    flash("Discord connected. Your eligible servers are ready to manage.", "success")
    return redirect(url_for("main.dashboard"))


def admin_dashboard_context(account=None):
    """Load commerce data for the single owner control centre."""
    with SessionLocal() as db:
        _ensure_services(db)
        orders = db.query(WebsiteOrder).order_by(WebsiteOrder.created_at.desc()).limit(200).all()
        accounts = db.query(WebsiteAccount).order_by(WebsiteAccount.created_at.desc()).limit(100).all()
        services = db.query(WebsiteService).order_by(WebsiteService.sort_order.asc()).all()
        _ensure_packages(db)
        packages = db.query(WebsitePackage).order_by(WebsitePackage.service_slug.asc(), WebsitePackage.sort_order.asc()).all()
        sales = db.query(SeasonalSale).order_by(SeasonalSale.created_at.desc()).all()
        branding = {}
        for svc in services:
            row = db.get(SiteSetting, "service_branding:" + svc.slug)
            try:
                branding[svc.slug] = json.loads(row.value) if row and row.value else {}
            except (TypeError, ValueError):
                branding[svc.slug] = {}
        invite_setting = db.get(SiteSetting, "marketplace_discord_invite")
        announcement_setting = db.get(SiteSetting, "marketplace_announcement")
        site_settings = {
            "discord_invite": invite_setting.value if invite_setting and invite_setting.value else DISCORD_INVITE,
            "announcement": announcement_setting.value if announcement_setting else "",
        }
        for key, default in [
            ("marketplace_logo_url", ""), ("marketplace_favicon_url", ""),
            ("theme_name", "Luxury Gold"), ("theme_bg", "#07080d"),
            ("theme_panel", "#11131b"), ("theme_accent", "#d4af37"),
            ("theme_accent2", "#f2d77a"), ("theme_text", "#f4f3ef"),
            ("theme_muted", "#a3a5b1"),
        ]:
            setting = db.get(SiteSetting, key)
            field = {"marketplace_logo_url": "logo_url", "marketplace_favicon_url": "favicon_url"}.get(key, key)
            site_settings[field] = setting.value if setting else default
        account_count = db.query(WebsiteAccount).count()
        pending_count = db.query(WebsiteOrder).filter(WebsiteOrder.status.in_([
            "awaiting_discord_ticket", "ticket_created", "discussion", "payment_pending", "accepted", "in_progress"
        ])).count()
    return _context(
        account, orders=orders, order_statuses=ORDER_STATUSES,
        account_count=account_count, pending_count=pending_count,
        accounts=accounts, service_rows=services, site_settings=site_settings,
        packages=packages, sales=sales, service_branding=branding,
    )


@marketplace_bp.get("/admin/marketplace")
@admin_required
def marketplace_admin(account):
    # Keep legacy bookmarks working; all admin work is handled at /admin.
    return redirect(url_for("main.admin"))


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
        brand = {"logo_url": request.form.get("logo_url", "").strip()[:500],
                 "animation": request.form.get("animation", "lift").strip()[:20]}
        brand_key = "service_branding:" + slug
        brand_row = db.get(SiteSetting, brand_key)
        if brand_row: brand_row.value = json.dumps(brand)
        else: db.add(SiteSetting(key=brand_key, value=json.dumps(brand)))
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
    logo_url = request.form.get("logo_url", "").strip()[:500]
    logo_file = request.files.get("logo_file")
    uploaded_logo = None
    if logo_file and logo_file.filename:
        logo_bytes = logo_file.stream.read(1_500_001)
        if not logo_bytes or len(logo_bytes) > 1_500_000:
            flash("Logo upload must be between 1 byte and 1.5 MB.", "error")
            return redirect(url_for("marketplace.marketplace_admin"))
        if logo_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            logo_mime = "image/png"
        elif logo_bytes.startswith(b"\xff\xd8\xff"):
            logo_mime = "image/jpeg"
        elif logo_bytes.startswith(b"RIFF") and logo_bytes[8:12] == b"WEBP":
            logo_mime = "image/webp"
        else:
            flash("Upload a valid PNG, JPG or WEBP image.", "error")
            return redirect(url_for("marketplace.marketplace_admin"))
        try:
            # Normalize uploaded brand marks to a compact, retina-ready WebP.
            with Image.open(BytesIO(logo_bytes)) as source:
                optimized = ImageOps.exif_transpose(source).convert("RGBA")
                optimized.thumbnail((512, 512), Image.Resampling.LANCZOS)
                output = BytesIO()
                optimized.save(output, format="WEBP", quality=82, method=6)
                logo_bytes = output.getvalue()
            uploaded_logo = "data:image/webp;base64," + base64.b64encode(logo_bytes).decode("ascii")
        except Exception:
            flash("The logo image could not be processed. Try a PNG, JPG or WEBP image.", "error")
            return redirect(url_for("marketplace.marketplace_admin"))
    theme_values = {
        "marketplace_logo_url": logo_url,
        "marketplace_favicon_url": request.form.get("favicon_url", "").strip()[:500],
        "theme_name": request.form.get("theme_name", "Custom").strip()[:60],
        "theme_bg": request.form.get("theme_bg", "#07080d").strip()[:7],
        "theme_panel": request.form.get("theme_panel", "#11131b").strip()[:7],
        "theme_accent": request.form.get("theme_accent", "#d4af37").strip()[:7],
        "theme_accent2": request.form.get("theme_accent2", "#f2d77a").strip()[:7],
        "theme_text": request.form.get("theme_text", "#f4f3ef").strip()[:7],
        "theme_muted": request.form.get("theme_muted", "#a3a5b1").strip()[:7],
    }
    presets = {
        "luxury": ("Luxury Gold", "#07080d", "#11131b", "#d4af37", "#f2d77a", "#f4f3ef", "#a3a5b1"),
        "winter": ("Winter Frost", "#101b2a", "#1b293a", "#60a5fa", "#dceeff", "#f4f7fb", "#aab7c4"),
        "diwali": ("Diwali Festival", "#160e24", "#28163b", "#f59e0b", "#ffd166", "#fff4dc", "#d6b88a"),
        "violet": ("Neon Violet", "#0d0a18", "#1b1430", "#8b5cf6", "#c4b5fd", "#f5f3ff", "#aaa3c2"),
        "ocean": ("Ocean Blue", "#06141c", "#0e2733", "#06b6d4", "#67e8f9", "#ecfeff", "#9cbcc4"),
    }
    selected_preset = request.form.get("theme_preset", "custom")
    if selected_preset in presets:
        values = presets[selected_preset]
        for key, value in zip(("theme_name", "theme_bg", "theme_panel", "theme_accent", "theme_accent2", "theme_text", "theme_muted"), values):
            theme_values[key] = value
    if any(not re.fullmatch(r"#[0-9a-fA-F]{6}", theme_values[k]) for k in ("theme_bg","theme_panel","theme_accent","theme_accent2","theme_text","theme_muted")):
        flash("Theme colours must be valid six-digit hex values.", "error")
        return redirect(url_for("marketplace.marketplace_admin"))
    if invite and not (invite.startswith("https://discord.gg/") or invite.startswith("https://discord.com/invite/")):
        flash("Enter a valid HTTPS Discord invite URL.", "error")
        return redirect(url_for("marketplace.marketplace_admin"))
    with SessionLocal() as db:
        if uploaded_logo:
            theme_values["marketplace_logo_url"] = uploaded_logo
        elif not logo_url:
            existing_logo = db.get(SiteSetting, "marketplace_logo_url")
            if existing_logo and existing_logo.value.startswith("data:image/"):
                theme_values["marketplace_logo_url"] = existing_logo.value
        for key, value in (
            ("marketplace_discord_invite", invite or DISCORD_INVITE),
            ("marketplace_announcement", announcement),
        ):
            row = db.get(SiteSetting, key)
            if row:
                row.value = value
            else:
                db.add(SiteSetting(key=key, value=value))
        for key, value in theme_values.items():
            row = db.get(SiteSetting, key)
            if row: row.value = value
            else: db.add(SiteSetting(key=key, value=value))
        db.commit()
    flash("Marketplace website settings saved.", "success")
    return redirect(url_for("marketplace.marketplace_admin"))

@marketplace_bp.post("/admin/marketplace/packages")
@admin_required
def create_marketplace_package(account):
    if request.form.get("csrf") != csrf_token(): abort(400)
    slug = request.form.get("service_slug", "").strip()
    name = request.form.get("name", "").strip()[:120]
    try: price = Decimal(request.form.get("price", "0")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError): price = Decimal("-1")
    if not name or price < 0 or price > Decimal("99999999"):
        flash("Enter a package name and valid non-negative price.", "error")
        return redirect(url_for("marketplace.marketplace_admin"))
    with SessionLocal() as db:
        _ensure_packages(db)
        if not db.get(WebsiteService, slug): abort(404)
        db.add(WebsitePackage(service_slug=slug, name=name,
            description=request.form.get("description", "").strip()[:1000], price=price,
            billing_period=request.form.get("billing_period", "one_time").strip()[:20],
            badge=request.form.get("badge", "").strip()[:40],
            enabled=request.form.get("enabled") == "on",
            sort_order=request.form.get("sort_order", 0, type=int)))
        db.commit()
    flash("Package added.", "success")
    return redirect(url_for("marketplace.marketplace_admin"))


@marketplace_bp.post("/admin/marketplace/packages/<int:package_id>")
@admin_required
def update_marketplace_package(account, package_id):
    if request.form.get("csrf") != csrf_token(): abort(400)
    try: price = Decimal(request.form.get("price", "0")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError): price = Decimal("-1")
    if price < 0 or price > Decimal("99999999"):
        flash("Enter a valid non-negative package price.", "error")
        return redirect(url_for("marketplace.marketplace_admin"))
    with SessionLocal() as db:
        _ensure_packages(db)
        p = db.get(WebsitePackage, package_id)
        if not p: abort(404)
        p.name = request.form.get("name", "").strip()[:120] or p.name
        p.description = request.form.get("description", "").strip()[:1000]
        p.price = price
        p.billing_period = request.form.get("billing_period", "one_time").strip()[:20]
        p.badge = request.form.get("badge", "").strip()[:40]
        p.enabled = request.form.get("enabled") == "on"
        p.sort_order = request.form.get("sort_order", 0, type=int)
        db.commit()
    flash("Package updated.", "success")
    return redirect(url_for("marketplace.marketplace_admin"))


@marketplace_bp.post("/admin/marketplace/sales")
@admin_required
def create_seasonal_sale(account):
    if request.form.get("csrf") != csrf_token(): abort(400)
    name = request.form.get("name", "").strip()[:120]
    kind = request.form.get("discount_type", "percent")
    try: value = Decimal(request.form.get("discount_value", "0")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError): value = Decimal("-1")
    if not name or kind not in {"percent","fixed"} or value <= 0 or (kind == "percent" and value > 100):
        flash("Enter a valid sale name and discount. Percentage discounts cannot exceed 100%.", "error")
        return redirect(url_for("marketplace.marketplace_admin"))
    def parse_date(raw):
        return datetime.fromisoformat(raw).replace(tzinfo=timezone.utc) if raw else None
    try:
        start, end = parse_date(request.form.get("starts_at","")), parse_date(request.form.get("ends_at",""))
        if start and end and end <= start: raise ValueError()
    except ValueError:
        flash("Invalid campaign dates. End must be after start; entered dates use UTC.", "error")
        return redirect(url_for("marketplace.marketplace_admin"))
    with SessionLocal() as db:
        db.add(SeasonalSale(name=name, description=request.form.get("description","").strip()[:500],
            discount_type=kind, discount_value=value, starts_at=start, ends_at=end,
            service_slugs=request.form.getlist("service_slugs"),
            package_ids=[int(x) for x in request.form.getlist("package_ids") if x.isdigit()],
            banner_text=request.form.get("banner_text","").strip()[:240],
            enabled=request.form.get("enabled") == "on"))
        db.commit()
    flash("Seasonal campaign created.", "success")
    return redirect(url_for("marketplace.marketplace_admin"))


@marketplace_bp.post("/admin/marketplace/sales/<int:sale_id>/toggle")
@admin_required
def toggle_seasonal_sale(account, sale_id):
    if request.form.get("csrf") != csrf_token(): abort(400)
    with SessionLocal() as db:
        sale = db.get(SeasonalSale, sale_id)
        if not sale: abort(404)
        sale.enabled = not sale.enabled
        db.commit()
    flash("Campaign status updated.", "success")
    return redirect(url_for("marketplace.marketplace_admin"))


@marketplace_bp.post("/admin/marketplace/sales/<int:sale_id>/delete")
@admin_required
def delete_seasonal_sale(account, sale_id):
    if request.form.get("csrf") != csrf_token(): abort(400)
    with SessionLocal() as db:
        sale = db.get(SeasonalSale, sale_id)
        if not sale: abort(404)
        db.delete(sale)
        db.commit()
    flash("Campaign deleted.", "success")
    return redirect(url_for("marketplace.marketplace_admin"))
