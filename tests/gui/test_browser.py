"""The interface in a real browser, from the first connection to verified rows."""

from __future__ import annotations

import sqlite3

import pytest

pytestmark = pytest.mark.browser


@pytest.fixture
def page(gui, browser):
    context = browser.new_context(viewport={"width": 1360, "height": 860})
    page = context.new_page()
    page.set_default_timeout(10_000)
    problems: list[str] = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.goto(gui.url)
    yield page
    context.close()
    assert problems == []


def open_database(page, name: str = "dev.db") -> None:
    page.get_by_role("link", name="Add a connection").click()
    page.get_by_label("Database type").select_option("sqlite")
    page.get_by_label("File").fill(name)
    page.get_by_role("button", name="Save and connect").click()
    page.get_by_role("link", name="Generate data").wait_for()


def test_from_connection_to_verified_rows(page, shop, tmp_path) -> None:
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    page.get_by_role("button", name="users", exact=True).click()
    page.get_by_label("Generator for status").select_option("choice")
    page.get_by_text("generator 'choice' needs values").wait_for()
    assert page.get_by_role("button", name="Insert into database").is_disabled()
    page.get_by_label("values *").fill("active, inactive")
    page.get_by_label("values *").press("Tab")
    page.get_by_role("table", name="Preview of users").wait_for()
    page.get_by_label("Rows for users").fill("40")
    page.get_by_label("Rows for users").press("Tab")

    page.get_by_role("button", name="Insert into database").click()
    insert = page.get_by_role("button", name="Insert 740 rows")
    page.get_by_label("Type dev.db to confirm").fill("dev")
    assert insert.is_disabled()
    page.get_by_label("Type dev.db to confirm").fill("dev.db")
    insert.click()
    page.get_by_text("Inserted 740 rows into dev.db").wait_for()
    page.get_by_role("dialog").get_by_role("button", name="Verify constraints").click()
    page.get_by_text("no violations").wait_for()
    connection = sqlite3.connect(tmp_path / "dev.db")
    assert connection.execute("SELECT count(*) FROM users").fetchone() == (40,)
    connection.close()


def test_quick_edits_do_not_undo_each_other(page, shop) -> None:
    """Regression: a second option was saved on top of the rule from before the first one."""
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    page.get_by_role("button", name="users", exact=True).click()
    page.get_by_label("Generator for status").select_option("choice")
    page.get_by_text("generator 'choice' needs values").wait_for()
    # Slow answers keep the old fields on the screen between the two edits.
    page.evaluate(
        "() => { const real = fetch; window.fetch = async (...a) => "
        "{ await new Promise((r) => setTimeout(r, 600)); return real(...a); }; }"
    )
    page.get_by_label("values *").fill("active, inactive")
    page.get_by_label("weights").fill("9, 1")
    page.get_by_label("weights").press("Tab")
    page.get_by_role("table", name="Preview of users").wait_for()
    assert page.get_by_label("values *").input_value() == "active, inactive"
    assert page.get_by_label("weights").input_value() == "9, 1"


def test_a_refresh_does_not_disturb_the_field_in_use(page, shop) -> None:
    """Regression: a new plan rebuilt the field, so selected text was kept instead of replaced."""
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    page.get_by_role("table", name="Preview of employees").wait_for()
    page.evaluate(
        "() => { const real = fetch; window.fetch = async (...a) => "
        "{ await new Promise((r) => setTimeout(r, 400)); return real(...a); }; }"
    )
    for label in ("Seed", "Rows for users"):
        page.get_by_label("Rows for orders").fill("50" if label == "Seed" else "60")
        page.get_by_label("Rows for orders").press("Tab")
        field = page.get_by_label(label, exact=True)
        field.click()
        page.keyboard.press("ControlOrMeta+A")
        page.wait_for_timeout(1300)  # the plan and the preview arrive now
        page.keyboard.type("7")
        page.wait_for_timeout(100)
        page.keyboard.type("7")
        page.keyboard.press("Tab")
        assert field.input_value() == "77"


def test_settings_survive_a_reload(page, shop) -> None:
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    page.get_by_label("Seed", exact=True).fill("777")
    page.get_by_label("Seed", exact=True).press("Tab")
    page.reload()
    assert page.get_by_label("Seed", exact=True).input_value() == "777"
    page.get_by_role("button", name="Configuration").click()
    assert "seed: 777" in page.get_by_label("YAML").input_value()


def test_schema_and_diagram(page, shop) -> None:
    open_database(page)
    page.get_by_role("link", name="Schema", exact=True).click()
    page.get_by_label("Search tables, columns and types").fill("shipped")
    assert page.locator(".side .item").count() == 1
    page.get_by_role("link", name="Show in diagram").click()
    page.locator(".node.on").wait_for()
    assert page.locator(".node").count() == 8
    assert page.locator(".edge").count() == 9
    assert page.locator(".edge.on").count() == 4
    page.keyboard.press("Escape")
    page.get_by_label("Find a table").fill("stor")
    page.get_by_label("Find a table").press("Enter")
    assert page.locator(".node.on").get_attribute("data-name") == "stores"

    box = page.locator(".node.on").bounding_box()
    page.mouse.move(box["x"] + 20, box["y"] + 10)
    page.mouse.down()
    page.mouse.move(box["x"] + 120, box["y"] + 60, steps=5)
    page.mouse.up()
    moved = page.locator(".node.on").bounding_box()
    assert abs(moved["x"] - box["x"] - 100) < 3


def test_names_from_the_database_are_not_markup(page, make_db) -> None:
    make_db('CREATE TABLE "<img src=x onerror=alert(1)>" (id INTEGER PRIMARY KEY, "<b>x</b>" TEXT)')
    open_database(page)
    for name in ("Schema", "Diagram", "Generate"):
        page.get_by_role("link", name=name, exact=True).click()
        page.get_by_text("<img src=x").first.wait_for(state="attached")
        assert page.locator("main img, main b").count() == 0


@pytest.mark.parametrize("width", [375, 768])
def test_small_screens_do_not_scroll_sideways(page, shop, width: int) -> None:
    open_database(page)
    page.set_viewport_size({"width": width, "height": 800})
    for path in ("", "connections", "schema", "diagram", "generate", "runs"):
        page.evaluate(f"location.hash = '#/{path}'")
        page.wait_for_timeout(200)
        assert page.evaluate("document.documentElement.scrollWidth") <= width


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_text_contrast(page, theme: str) -> None:
    page.emulate_media(color_scheme=theme)
    ratios = page.evaluate(
        """() => {
          const c = getComputedStyle(document.documentElement);
          const lum = (name) => {
            const n = parseInt(c.getPropertyValue(name).trim().slice(1), 16);
            const [r, g, b] = [n >> 16, (n >> 8) & 255, n & 255].map((v) => {
              v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
            return 0.2126 * r + 0.7152 * g + 0.0722 * b;
          };
          const pairs = [["--ink","--bg"],["--muted","--bg"],["--muted","--surface"],["--muted","--sunken"],
            ["--accent","--bg"],["--accent","--accent-soft"],["--accent-ink","--accent"],["--key","--key-soft"],
            ["--link","--link-soft"],["--bad","--bad-soft"],["--warn","--warn-soft"]];
          return pairs.map(([a, b]) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
            return [a, b, (x + 0.05) / (y + 0.05)]; });
        }"""
    )
    assert [r for r in ratios if r[2] < 4.5] == []
