"""
HTML card -> PNG renderer (extracted & simplified from image_generator.py).

Original: Playwright screenshot of a Handlebars-style HTML template, uploaded
to S3. This kit version renders locally to a file — swap the return for an
upload call when you need hosted URLs.

Templates use {{variable}} substitution. {{base_css}} is injected automatically;
{{ground_bg}} / {{ground_tx}} come from the chosen visual ground.
"""
import logging
import os
from pathlib import Path
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"

GROUNDS = {
    "paper": {"ground_bg": "#fdfcf8", "ground_tx": "#1a1a1a"},
    "dark":  {"ground_bg": "#141414", "ground_tx": "#f0f0f0"},
}

WIDTH, HEIGHT = 1200, 675


class CardRenderer:
    def __init__(self, template_dir: Optional[Path] = None,
                 width: int = WIDTH, height: int = HEIGHT):
        self.template_dir = Path(template_dir or TEMPLATE_DIR)
        self.width, self.height = width, height

    def render(self, template_file: str, variables: Dict[str, Any],
               ground: str = "paper", out_path: Optional[str] = None) -> str:
        """Render template_file with variables -> PNG at out_path. Returns path."""
        from playwright.sync_api import sync_playwright

        ground = ground if ground in GROUNDS else "paper"
        variables = {**GROUNDS[ground], **variables}
        html = (self.template_dir / template_file).read_text()
        html = html.replace("{{base_css}}", "")
        for key, value in variables.items():
            html = html.replace("{{" + key + "}}", str(value))

        out = out_path or f"/tmp/card-{os.getpid()}.png"
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": self.width, "height": self.height})
            page.set_content(html, wait_until="networkidle")
            page.screenshot(path=out, full_page=False)
            browser.close()
        logger.info(f"🖼️ Card rendered: {out}")
        return out
