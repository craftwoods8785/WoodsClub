import re

from database.core import SessionLocal
from database.models import WebsiteAccount, WebsiteDiscordLink, WebsiteOrder, WebsitePackage
from website import app


def csrf_from(response):
    match = re.search(r'name="csrf" value="([^"]+)"', response.get_data(as_text=True))
    assert match, "CSRF token was not rendered"
    return match.group(1)


client = app.test_client()

for path in ("/", "/auth/login", "/auth/register"):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)

register_page = client.get("/auth/register")
response = client.post("/auth/register", data={
    "csrf": csrf_from(register_page),
    "username": "ci_marketplace_user",
    "first_name": "CI",
    "last_name": "Tester",
    "email": "ci-marketplace@example.invalid",
    "password": "CI-test-password-123",
    "repeat_password": "CI-test-password-123",
}, follow_redirects=True)
assert response.status_code == 200
assert b"Website Development" in response.data

# The order flow requires a previously verified Discord identity.
with SessionLocal() as db:
    account = db.query(WebsiteAccount).filter_by(email="ci-marketplace@example.invalid").one()
    db.add(WebsiteDiscordLink(
        discord_user_id=987654321,
        account_id=account.id,
        discord_username="ci_owner",
        display_name="CI Owner",
        guilds=[],
    ))
    db.commit()

pricing_page = client.get("/services/minecraft-plugin")
assert pricing_page.status_code == 200
assert b"Small Plugin" in pricing_page.data
with SessionLocal() as db:
    package = db.query(WebsitePackage).filter_by(
        service_slug="minecraft-plugin", name="Small Plugin", enabled=True
    ).one()
    package_id = package.id

form_page = client.get(f"/orders/new/minecraft-plugin?package_id={package_id}")
assert form_page.status_code == 200
assert b"Review your order" in form_page.data
assert b"Small Plugin" in form_page.data
response = client.post(f"/orders/new/minecraft-plugin?package_id={package_id}", data={
    "csrf": csrf_from(form_page),
    "project_title": "CI plugin request",
    "payment_method": "UPI",
    "phone_number": "9876543210",
    "minecraft_version": "1.21.11",
    "server_software": "Paper",
    "plugin_features": "CI-only plugin feature brief",
    "requirements": "CI-only test order. No delivery requested.",
}, follow_redirects=True)
assert response.status_code == 200
assert any(label in response.data for label in (
    b"Join WoodsClub Discord",
    b"Open WoodsClub Discord",
    b"Open your Discord ticket",
)), response.get_data(as_text=True)
assert b"Small Plugin" in response.data
assert b"149.00" in response.data

client.get("/account/logout")
login_page = client.get("/auth/login")
response = client.post("/auth/login", data={
    "csrf": csrf_from(login_page),
    "identity": "ci_marketplace_user",
    "password": "CI-test-password-123",
}, follow_redirects=True)
assert response.status_code == 200
assert b"Your latest orders" in response.data

with SessionLocal() as db:
    account = db.query(WebsiteAccount).filter_by(email="ci-marketplace@example.invalid").one()
    order = db.query(WebsiteOrder).filter_by(account_id=account.id).one()
    order_id = order.id

# The legacy marketplace-admin URL now redirects to the unified owner
# control centre. Simulate the Discord owner OAuth session after verifying
# that the linked website account is the configured owner.
with client.session_transaction() as sess:
    sess["discord_user"] = {
        "id": "987654321",
        "username": "ci_owner",
        "avatar": None,
        "guilds": [],
    }

admin_page = client.get("/admin/marketplace", follow_redirects=True)
assert admin_page.status_code == 200, admin_page.status_code
assert b"One control center." in admin_page.data
assert b"Website theme editor" in admin_page.data
assert b"SEASONAL PROMOTIONS" in admin_page.data
assert b"UNLIMITED PACKAGE MANAGER" in admin_page.data
assert order_id.encode() in admin_page.data

print("WoodsClub marketplace registration, pricing, package order flow and admin rendering OK")