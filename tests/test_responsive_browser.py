import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database.core import SessionLocal
from database.models import WebsiteAccount, WebsiteDiscordLink, WebsitePackage
from website import app as flask_app

try:
    from playwright.sync_api import sync_playwright
except ModuleNotFoundError:
    sync_playwright = None


BASE_URL = "http://127.0.0.1:5000"
VIEWPORTS = [
    {"name": "small Android", "width": 360, "height": 800},
    {"name": "large phone", "width": 390, "height": 844},
    {"name": "tablet", "width": 768, "height": 1024},
    {"name": "desktop", "width": 1440, "height": 900},
]
PAGES = [
    "/",
    "/services",
    "/service/website-development",
    "/services/website-development",
    "/packages/1",
    "/auth/login",
    "/auth/register",
]


@unittest.skipIf(sync_playwright is None, "Playwright is installed only in the responsive-browser workflow job")
class ResponsiveBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()
        cls.page = cls.browser.new_page()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def test_pages_have_no_horizontal_overflow_at_target_viewports(self):
        for viewport in VIEWPORTS:
            self.page.set_viewport_size({
                "width": viewport["width"],
                "height": viewport["height"],
            })
            for path in PAGES:
                with self.subTest(viewport=viewport["name"], path=path):
                    response = self.page.goto(BASE_URL + path, wait_until="networkidle")
                    self.assertIsNotNone(response, f"No response for {path}")
                    self.assertEqual(response.status, 200, f"{path} returned {response.status}")
                    widths = self.page.evaluate("""() => ({
                        viewport: window.innerWidth,
                        document: document.documentElement.scrollWidth,
                        body: document.body.scrollWidth
                    })""")
                    self.assertLessEqual(
                        widths["document"], widths["viewport"] + 1,
                        f"Horizontal overflow on {path} at {viewport['name']}: {widths}",
                    )
                    self.assertLessEqual(
                        widths["body"], widths["viewport"] + 1,
                        f"Body overflow on {path} at {viewport['name']}: {widths}",
                    )

    def test_mobile_navigation_opens_and_closes(self):
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.goto(BASE_URL + "/", wait_until="networkidle")
        toggle = self.page.locator("#mp-mobile-menu-toggle")
        nav = self.page.locator("#mp-primary-nav")
        self.assertTrue(toggle.is_visible())
        toggle.click()
        self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
        self.assertIn("is-open", nav.get_attribute("class") or "")
        toggle.click()
        self.assertEqual(toggle.get_attribute("aria-expanded"), "false")
        self.assertNotIn("is-open", nav.get_attribute("class") or "")

    def test_winter_snow_particles_and_button_caps_are_rendered(self):
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.goto(BASE_URL + "/", wait_until="networkidle")
        self.page.evaluate("""() => {
            const layer = document.getElementById("wc-season-layer");
            if (layer) layer.remove();
            document.body.dataset.seasonTheme = "winter";
            document.body.dataset.seasonEffects = "on";
            document.body.dataset.seasonIntensity = "2";
            document.body.classList.remove("wc-reduced-motion");
            try { localStorage.removeItem("wc-reduced-motion"); } catch (_) {}
        }""")
        self.page.add_script_tag(url=BASE_URL + "/static/js/seasonal-effects.js")
        self.assertGreater(self.page.locator("#wc-season-layer .wc-season-particle").count(), 0)
        menu_toggle = self.page.locator("#mp-mobile-menu-toggle")
        self.assertTrue(menu_toggle.locator(".wc-button-snow").count() > 0)
        self.assertEqual(
            menu_toggle.locator(".wc-button-snow").evaluate("(node) => getComputedStyle(node).pointerEvents"),
            "none",
        )
        menu_toggle.click()
        self.assertEqual(menu_toggle.get_attribute("aria-expanded"), "true")

    def test_order_review_requires_confirmation_before_submit(self):
        flask_app.config["SESSION_COOKIE_SECURE"] = False
        client = flask_app.test_client()
        client.get("/service/minecraft-plugin")
        register_page = client.get("/auth/register")
        csrf_match = re.search(r'name="csrf" value="([^"]+)"', register_page.get_data(as_text=True))
        self.assertIsNotNone(csrf_match)
        registration = client.post("/auth/register", data={
            "csrf": csrf_match.group(1),
            "username": "ci_browser_customer",
            "first_name": "Browser",
            "last_name": "Customer",
            "email": "ci-browser-customer@example.invalid",
            "password": "CI-browser-password-123",
            "repeat_password": "CI-browser-password-123",
        }, follow_redirects=False)
        self.assertEqual(registration.status_code, 302)
        with SessionLocal() as db:
            account = db.query(WebsiteAccount).filter_by(email="ci-browser-customer@example.invalid").one()
            db.add(WebsiteDiscordLink(
                discord_user_id=9988776655,
                account_id=account.id,
                discord_username="ci_browser_customer",
                display_name="CI Browser Customer",
                guilds=[],
            ))
            package = db.query(WebsitePackage).filter_by(
                service_slug="minecraft-plugin", name="Small Plugin", enabled=True
            ).one()
            package_id = package.id
            db.commit()
        cookie = client.get_cookie("session")
        self.assertIsNotNone(cookie)
        context = self.browser.new_context(viewport={"width": 390, "height": 844})
        context.add_cookies([{
            "name": "session",
            "value": cookie.value,
            "url": BASE_URL,
        }])
        page = context.new_page()
        page.goto(BASE_URL + f"/orders/new/minecraft-plugin?package_id={package_id}", wait_until="networkidle")
        page.locator('[name="project_title"]').fill("CI Browser Order")
        page.locator('[name="payment_method"]').fill("UPI")
        page.locator('[name="phone_number"]').fill("9876543210")
        page.locator('[name="minecraft_version"]').fill("1.21.11")
        page.locator('[name="server_software"]').fill("Paper")
        page.locator('[name="plugin_features"]').fill("A test plugin feature brief")
        page.locator('[name="requirements"]').fill("CI-only order review test.")
        page.locator('form[data-order-form] button[type="submit"]').click()
        review = page.locator("[data-order-review]")
        self.assertTrue(review.is_visible())
        self.assertIn("CI Browser Order", review.inner_text())
        self.assertIn("Small Plugin", review.inner_text())
        page.locator("[data-order-confirm]").click()
        page.wait_for_url(re.compile(r".*/orders/WC-[A-F0-9]+$"))
        self.assertIn("ORDER CONFIRMATION", page.locator("body").inner_text())
        self.assertIn("CI Browser Order", page.locator("body").inner_text())
        context.close()

        with client.session_transaction() as session:
            session["discord_user"] = {
                "id": "9988776655",
                "username": "ci_browser_customer",
                "avatar": None,
                "guilds": [],
            }
        admin_cookie = client.get_cookie("session")
        admin_context = self.browser.new_context(viewport={"width": 390, "height": 844})
        admin_context.add_cookies([{
            "name": "session",
            "value": admin_cookie.value,
            "url": BASE_URL,
        }])
        admin_page = admin_context.new_page()
        for path in ("/admin", "/admin/marketplace"):
            for width in (390, 1440):
                admin_page.set_viewport_size({"width": width, "height": 900})
                response = admin_page.goto(BASE_URL + path, wait_until="networkidle")
                self.assertIsNotNone(response)
                self.assertEqual(response.status, 200, f"{path} returned {response.status}")
                widths = admin_page.evaluate("""() => ({
                    viewport: window.innerWidth,
                    document: document.documentElement.scrollWidth,
                    body: document.body.scrollWidth
                })""")
                self.assertLessEqual(widths["document"], width + 1, f"Admin overflow at {path}: {widths}")
                self.assertLessEqual(widths["body"], width + 1, f"Admin body overflow at {path}: {widths}")
        admin_context.close()


if __name__ == "__main__":
    unittest.main()
