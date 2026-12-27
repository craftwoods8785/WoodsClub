from pathlib import Path
import unittest

from jinja2 import Environment, FileSystemLoader, StrictUndefined, TemplateSyntaxError


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = ROOT / "website" / "templates"


class TemplateSyntaxTests(unittest.TestCase):
    def test_every_website_template_parses(self):
        env = Environment(
            loader=FileSystemLoader(str(TEMPLATE_DIR)),
            extensions=["jinja2.ext.do", "jinja2.ext.loopcontrols"],
            undefined=StrictUndefined,
        )
        templates = sorted(TEMPLATE_DIR.rglob("*.html"))
        self.assertTrue(templates, "No website templates were discovered")
        failures = []
        for path in templates:
            relative = path.relative_to(TEMPLATE_DIR).as_posix()
            try:
                env.get_template(relative)
            except TemplateSyntaxError as exc:
                failures.append(f"{relative}:{exc.lineno}: {exc.message}")
        self.assertFalse(failures, "\n".join(failures))


if __name__ == "__main__":
    unittest.main()
