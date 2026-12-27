import unittest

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


if __name__ == "__main__":
    unittest.main()
