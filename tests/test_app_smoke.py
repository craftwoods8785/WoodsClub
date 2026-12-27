import re
import unittest
from urllib.parse import parse_qs, urlparse

from website import app as flask_app
from database.core import SessionLocal
from database.models import WebsitePackage


class MarketplaceSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        flask_app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        cls.client = flask_app.test_client()
        cls.client.get('/service/website-development')

    def test_public_marketplace_pages_render(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/services").status_code, 200)
        self.assertEqual(self.client.get("/service/website-development").status_code, 200)
        self.assertEqual(self.client.get("/services/website-development").status_code, 200)

    def test_package_detail_and_order_login_redirect(self):
        with SessionLocal() as db:
            package = db.query(WebsitePackage).filter_by(
                service_slug="website-development", enabled=True
            ).order_by(WebsitePackage.id.asc()).first()
            self.assertIsNotNone(package)
            package_id = package.id
        response = self.client.get(f"/packages/{package_id}")
        self.assertEqual(response.status_code, 200)
        order = self.client.get(
            f"/orders/new/website-development?package_id={package_id}",
            follow_redirects=False,
        )
        self.assertEqual(order.status_code, 302)
        destination = urlparse(order.headers["Location"])
        self.assertEqual(destination.path, "/auth/login")
        next_path = parse_qs(destination.query).get("next", [""])[0]
        self.assertEqual(next_path, f"/orders/new/website-development?package_id={package_id}")

    def test_registration_preserves_requested_order_destination(self):
        response = self.client.get("/auth/register")
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as session:
            csrf = session["csrf"]
        destination = "/orders/new/website-development?package_id=1"
        result = self.client.post("/auth/register", data={
            "csrf": csrf,
            "username": "ci_user_woodsclub",
            "first_name": "CI",
            "last_name": "Tester",
            "email": "ci-woodsclub@example.invalid",
            "password": "test-password-123",
            "repeat_password": "test-password-123",
            "next": destination,
        }, follow_redirects=False)
        self.assertEqual(result.status_code, 302)
        self.assertEqual(result.headers["Location"], destination)
        order_form = self.client.get(destination)
        self.assertEqual(order_form.status_code, 200)
        self.assertIn(b"Review your order", order_form.data)

        self.client.get("/account/logout")
        login_page = self.client.get("/auth/login?next=" + destination.replace("&", "%26"))
        self.assertEqual(login_page.status_code, 200)
        with self.client.session_transaction() as session:
            login_csrf = session["csrf"]
        login_result = self.client.post("/auth/login", data={
            "csrf": login_csrf,
            "identity": "ci_user_woodsclub",
            "password": "test-password-123",
            "next": destination,
        }, follow_redirects=False)
        self.assertEqual(login_result.status_code, 302)
        self.assertEqual(login_result.headers["Location"], destination)
        denied = self.client.get("/admin/marketplace")
        self.assertEqual(denied.status_code, 403)

    def test_not_found_uses_branded_error_page(self):
        response = self.client.get("/this-route-does-not-exist")
        self.assertEqual(response.status_code, 404)
        self.assertIn(b"Lost in the woods?", response.data)


if __name__ == "__main__":
    unittest.main()
