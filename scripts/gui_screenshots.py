"""Take the interface screenshots in docs/images from the running application.

python scripts/gui_screenshots.py            # Chromium from Playwright
SCHEMAVIZ_TEST_BROWSER=msedge python scripts/gui_screenshots.py
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from schemaviz.gui import GuiServer

ROOT = Path(__file__).parent.parent
IMAGES = ROOT / "docs" / "images"


def shoot(page: Page) -> None:
    def save(name: str) -> None:
        page.wait_for_timeout(500)
        page.screenshot(path=IMAGES / f"gui-{name}.png")

    page.get_by_role("link", name="Add a connection").click()
    page.get_by_label("Name").fill("Shop, development")
    page.get_by_label("Database type").select_option("sqlite")
    page.get_by_label("File").fill("shop_dev.db")
    # Do not publish the path of the temporary folder.
    page.locator(".detail small").evaluate(
        "e => e.textContent = 'A full path, or relative to C:\\\\projects\\\\shop'"
    )
    page.get_by_role("button", name="Test connection").click()
    page.get_by_text("Connected to").wait_for()
    save("connections")
    page.get_by_role("button", name="Save and connect").click()
    page.get_by_role("link", name="Generate data").wait_for()
    page.get_by_role("link", name="Schema", exact=True).click()
    page.get_by_role("button", name="orders").click()
    save("schema")
    page.get_by_role("link", name="Diagram", exact=True).click()
    save("diagram")
    page.get_by_role("link", name="Generate", exact=True).click()
    page.get_by_label("Rows for orders").fill("500")
    page.get_by_label("Rows for orders").press("Tab")
    page.get_by_role("button", name="users", exact=True).click()
    page.get_by_label("Generator for status").select_option("choice")
    page.get_by_label("values *").fill("active, inactive")
    page.get_by_label("values *").press("Tab")
    page.get_by_label("weights").fill("9, 1")
    page.get_by_label("weights").press("Tab")
    page.get_by_role("table", name="Preview of users").wait_for()
    save("generate")
    page.get_by_role("button", name="Use dark theme").click()
    save("generate-dark")


def main() -> None:
    ddl = (ROOT / "examples" / "shop.sql").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        os.environ["SCHEMAVIZ_HOME"] = str(Path(folder) / "home")
        os.chdir(folder)
        connection = sqlite3.connect("shop_dev.db")
        connection.executescript(ddl)
        connection.close()
        server = GuiServer()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.environ.get("SCHEMAVIZ_TEST_BROWSER"))
            page = browser.new_page(viewport={"width": 1280, "height": 800}, color_scheme="light")
            page.goto(server.url)
            shoot(page)
            browser.close()
        server.service.close()
        server.shutdown()
        server.server_close()
        os.chdir(ROOT)


if __name__ == "__main__":
    main()
