"""The interface in a real browser, from the first connection to verified rows."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser
EXAMPLES = Path(__file__).parents[2] / "examples"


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
    page.get_by_role("link", name="Add a connection step by step").click()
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


def test_a_dialog_shows_the_latest_counts(page, shop) -> None:
    """Regression: opened right after a change, it showed the counts from before."""
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    page.get_by_role("table", name="Preview of employees").wait_for()
    page.evaluate(
        "() => { const real = fetch; window.fetch = async (...a) => "
        "{ await new Promise((r) => setTimeout(r, 500)); return real(...a); }; }"
    )
    page.get_by_label("Rows for users").fill("40")
    page.get_by_role("button", name="Insert into database").click()
    page.get_by_role("button", name="Insert 740 rows").wait_for()
    page.get_by_role("button", name="Close").click()
    page.get_by_label("Rows for users").fill("50")
    page.get_by_role("button", name="Export files").click()
    page.get_by_role("button", name="Export 750 rows").wait_for()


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
    panel = page.get_by_role("complementary", name="Selected table")
    assert panel.get_by_text("shipped_at").count() == 1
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


def test_paste_an_address_and_see_the_diagram(page, shop, tmp_path) -> None:
    address = page.get_by_label("Database URL, SQLite file or SQL script")
    address.fill("missing.db")
    page.get_by_role("button", name="Connect", exact=True).click()
    page.get_by_text("SQLite file not found").wait_for()
    address.fill(str(tmp_path / "dev.db"))
    address.press("Enter")
    page.get_by_role("button", name="Fit everything").wait_for()
    assert page.locator(".node").count() == 8

    page.locator('[data-name="orders"]').click()
    page.get_by_label("Show only related tables").check()
    assert page.locator(".node").count() == 5
    panel = page.get_by_role("complementary", name="Selected table")
    # The panel must not cover any of the tables it is about.
    edge = panel.bounding_box()["x"]
    boxes = [node.bounding_box() for node in page.locator(".node").all()]
    assert all(b["x"] + b["width"] <= edge for b in boxes)
    panel.get_by_role("button", name="payments").click()
    assert page.locator(".node.on").get_attribute("data-name") == "payments"
    assert page.locator(".node").count() == 2
    panel.get_by_role("button", name="Close the details").click()
    assert page.locator(".node").count() == 8


def test_an_sql_script_instead_of_a_database(page, tmp_path) -> None:
    script = tmp_path / "schema.sql"
    script.write_text((EXAMPLES / "shop.sql").read_text(encoding="utf-8"), encoding="utf-8")
    page.get_by_label("Database URL, SQLite file or SQL script").fill("schema.sql")
    page.get_by_role("button", name="Connect", exact=True).click()
    page.get_by_text("not clear from this script").wait_for()
    page.get_by_role("link", name="Add a connection step by step").click()
    page.get_by_text("Read an SQL script").click()
    page.locator("#c-script").fill("schema.sql")
    page.get_by_label("Written for").select_option("postgresql")
    page.get_by_role("button", name="Test connection").click()
    page.get_by_text("Read postgresql").wait_for()
    page.get_by_role("button", name="Save and connect").click()
    page.get_by_role("link", name="Generate data").click()
    page.get_by_role("table", name="Preview of employees").wait_for()
    assert page.get_by_role("button", name="Insert into database").count() == 0
    page.get_by_role("button", name="Export files").click()
    page.get_by_role("button", name="Export 800 rows").click()
    page.get_by_text("Wrote 800 rows").wait_for()
    page.reload()
    page.get_by_role("link", name="Overview").click()
    page.get_by_text("schema file").first.wait_for()
    assert page.get_by_role("button", name="Verify constraints").count() == 0


def test_example_database(page) -> None:
    page.get_by_role("button", name="Try an example database").click()
    page.get_by_role("button", name="Fit everything").wait_for()
    assert page.get_by_text("Example shop").is_visible()


@pytest.mark.parametrize(
    ("kind", "start"), [("png", b"\x89PNG"), ("svg", b"<svg"), ("mermaid", b"erDiagram")]
)
def test_saving_the_diagram(page, shop, kind: str, start: bytes) -> None:
    open_database(page)
    with page.expect_download() as download:
        page.get_by_label("Save the diagram").select_option(kind)
    with open(download.value.path(), "rb") as file:
        content = file.read()
    assert content.startswith(start)
    assert b"var(--" not in content


LAYOUT_CHECK = """async () => {
  const { arrange, height, WIDTH, edgeKey } = await import('/layout.js');
  let seed = 7;
  const random = () => (seed = (seed * 48271) % 2147483647) / 2147483647;
  const found = [];
  for (let round = 0; round < 60; round++) {
    const size = 4 + Math.floor(random() * 40);
    const tables = Array.from({ length: size }, (_, i) =>
      ({ name: `t${i}`, columns: [{ name: 'id' }], foreign_keys: [] }));
    for (let i = 0; i < size * 1.3; i++) {
      const a = tables[Math.floor(random() * size)], b = Math.floor(random() * size);
      a.columns.push({ name: `c${i}` });
      a.foreign_keys.push({ columns: [`c${i}`], table: `t${b}`, ref_columns: ['id'] });
    }
    const { positions, bends } = arrange(tables, (t) => t.columns);
    const boxes = tables.map((t) => ({ name: t.name, ...positions.get(t.name), h: height(t.columns) }));
    for (const a of boxes) for (const b of boxes) {
      if (a.name < b.name && a.x < b.x + WIDTH && b.x < a.x + WIDTH && a.y < b.y + b.h && b.y < a.y + a.h)
        found.push(`${a.name} overlaps ${b.name}`);
    }
    for (const t of tables) for (const fk of t.foreign_keys) {
      const bend = bends.get(edgeKey(t, fk));
      if (!bend) continue;
      const { lanes, slots } = bend, name = `${t.name} to ${fk.table}`;
      // Horizontal parts pass a column in the slot reserved for them.
      slots.forEach((y, i) => { for (const b of boxes) {
        if (b.x < lanes[i + 1] && b.x + WIDTH > lanes[i] && y > b.y && y < b.y + b.h) found.push(`${name} behind ${b.name}`);
      } });
      // Vertical parts stay between the columns.
      const ends = [positions.get(t.name), positions.get(fk.table)];
      const linked = new Set(tables.flatMap((o) => o.foreign_keys.filter((f) => f.table !== o.name).flatMap((f) => [o.name, f.table])));
      for (const x of lanes) for (const b of boxes) {
        if (linked.has(b.name) && x > b.x && x < b.x + WIDTH) found.push(`${name} through ${b.name}`);
      }
      if (ends.some((p) => !Number.isFinite(p.x + p.y))) found.push(`${name} has no position`);
    }
  }
  return found.slice(0, 10);
}"""


def test_lines_never_run_behind_tables(page) -> None:
    """Checks the layout with random schemas, including cycles."""
    assert page.evaluate(LAYOUT_CHECK) == []


def test_names_from_the_database_are_not_markup(page, make_db) -> None:
    make_db('CREATE TABLE "<img src=x onerror=alert(1)>" (id INTEGER PRIMARY KEY, "<b>x</b>" TEXT)')
    open_database(page)
    for name in ("Schema", "Diagram", "Generate"):
        page.get_by_role("link", name=name, exact=True).click()
        page.get_by_text("<img src=x").first.wait_for(state="attached")
        assert page.locator("main img, main b").count() == 0


def test_the_preview_follows_the_open_table(page, shop) -> None:
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    page.get_by_role("table", name="Preview of employees").wait_for()
    page.get_by_role("button", name="orders", exact=True).click()
    page.get_by_role("table", name="Preview of orders").wait_for()
    page.get_by_role("button", name="payments", exact=True).click()
    page.get_by_label("Generate payments").uncheck()
    page.get_by_text("No rows are generated for payments").wait_for()


def test_the_distribution_follows_the_table_and_the_rules(page, shop) -> None:
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    page.get_by_role("button", name="users", exact=True).click()
    page.get_by_role("tab", name="Distribution").click()
    status = page.locator(".dist", has=page.get_by_role("heading", name="status"))
    status.get_by_text("no NULL · 2 different").wait_for()

    # A new rule shows its effect without leaving the tab.
    page.get_by_label("Generator for status").select_option("constant")
    page.get_by_role("tab", name="Plan (1 message)").wait_for()
    page.get_by_label("value *").fill("inactive")
    page.get_by_label("value *").press("Tab")
    page.get_by_role("tab", name="Distribution").click()
    status.get_by_text("no NULL · 1 different").wait_for()
    assert status.locator(".num").first.inner_text() == "100%"

    page.get_by_role("button", name="products", exact=True).click()
    price = page.locator(".dist", has=page.get_by_role("heading", name="price"))
    bars = price.locator(".mark")
    # Longer bars for higher counts: the first range of a price is the most common one.
    heights = [bar.bounding_box()["height"] for bar in bars.all()]
    assert heights[0] == max(heights)
    assert heights[0] > 3 * heights[-1]
    before = price.locator(".readout").inner_text()
    for _ in range(20):  # the text may follow the pointer a moment later
        bars.last.hover()
        if price.locator(".readout").inner_text() != before:
            break
        page.mouse.move(0, 0)
        page.wait_for_timeout(100)
    assert price.locator(".readout").inner_text() != before
    price.get_by_text("All numbers").click()
    assert price.get_by_role("rowheader", name="Standard deviation").is_visible()


def test_a_change_while_the_distribution_is_calculated(page, shop) -> None:
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    page.get_by_role("table", name="Preview of employees").wait_for()
    page.evaluate(
        "() => { const real = fetch; window.fetch = async (...a) => "
        "{ await new Promise((r) => setTimeout(r, 400)); return real(...a); }; }"
    )
    page.get_by_role("tab", name="Distribution").click()
    page.get_by_role("tab", name="Preview").click()
    page.get_by_label("Rows for employees").fill("30")
    page.get_by_label("Rows for employees").press("Tab")
    page.get_by_text("730 rows in total").wait_for()
    page.get_by_role("tab", name="Distribution").click()
    page.get_by_text("no NULL · 30 different").first.wait_for()


def test_the_chart_shows_what_the_server_calculated(page, shop) -> None:
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    page.get_by_role("button", name="users", exact=True).click()
    with page.expect_response("**/api/distribution") as answer:
        page.get_by_role("tab", name="Distribution").click()
    age = answer.value.json()["tables"]["users"]["columns"]["age"]
    card = page.locator(".dist", has=page.get_by_role("heading", name="age"))
    card.locator(".slot").first.wait_for()
    assert card.locator(".slot").count() == len(age["histogram"])
    card.get_by_text("All numbers").click()
    rows = {
        r.locator("th").inner_text(): r.locator("td").inner_text() for r in card.locator("tr").all()
    }
    assert rows["NULL"] == str(age["nulls"])
    assert (rows["Smallest"], rows["Largest"]) == (str(age["min"]), str(age["max"]))
    first = age["histogram"][0]
    label = (
        f"{first['from']} – {first['to']}"
        if first["to"] - first["from"] > 1
        else str(first["from"])
    )
    assert rows[label].startswith(f"{first['count']} (")


def test_the_report_of_an_export_has_the_distribution(page, shop) -> None:
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    page.get_by_role("button", name="Export files").click()
    page.get_by_role("button", name="Export 800 rows").click()
    page.get_by_text("Wrote 800 rows").wait_for()
    dialog = page.get_by_role("dialog")
    dialog.locator(".fold summary", has_text="products").click()
    dialog.get_by_role("heading", name="price").wait_for()


def test_more_settings_stay_open_while_a_plan_arrives(page, shop) -> None:
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    page.get_by_role("table", name="Preview of employees").wait_for()
    page.get_by_role("button", name="en_US, 2024 to 2026").click()
    page.get_by_label("Locale").fill("de_DE")
    page.get_by_label("Locale").press("Tab")
    page.locator("#g-more", has_text="de_DE, 2024 to 2026").wait_for()
    page.wait_for_timeout(500)  # the plan and the preview arrive
    assert page.get_by_label("Batch size").is_visible()
    page.keyboard.press("Escape")
    assert not page.get_by_label("Batch size").is_visible()


def test_the_border_above_the_preview_moves_and_is_remembered(page, shop) -> None:
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    grip = page.get_by_role("separator", name="Height of the column rules")
    before = grip.bounding_box()
    page.mouse.move(before["x"] + 200, before["y"] + 3)
    page.mouse.down()
    page.mouse.move(before["x"] + 200, before["y"] - 97, steps=4)
    page.mouse.up()
    dragged = grip.bounding_box()
    assert abs(before["y"] - dragged["y"] - 100) < 10
    grip.press("ArrowUp")
    moved = grip.bounding_box()
    assert moved["y"] < dragged["y"]
    page.reload()
    assert abs(grip.bounding_box()["y"] - moved["y"]) < 2


def test_deleting_a_connection_asks_first(page, shop, tmp_path) -> None:
    open_database(page)
    page.get_by_role("link", name="Connections", exact=True).click()
    page.get_by_role("button", name="Delete", exact=True).click()
    page.get_by_role("button", name="Keep").click()
    page.get_by_role("button", name="Delete", exact=True).click()
    page.get_by_role("button", name="Delete connection").click()
    page.get_by_text("Saved connections appear here").wait_for()
    assert (tmp_path / "dev.db").exists()


def test_a_double_click_opens_the_details(page, shop) -> None:
    """Regression: the first click drew the tables again, so no double click was reported."""
    open_database(page)
    page.locator('[data-name="payments"]').dblclick()
    page.get_by_role("heading", name="payments").wait_for()
    assert "#/schema/payments" in page.url


def test_every_page_can_be_reached_on_a_phone(page, shop) -> None:
    open_database(page)
    page.set_viewport_size({"width": 375, "height": 760})
    for name in ("Overview", "Connections", "Schema", "Diagram", "Generate", "Runs"):
        link = page.get_by_role("link", name=name, exact=True)
        box = link.bounding_box()
        assert box["x"] >= 0
        assert box["x"] + box["width"] <= 375
        assert box["y"] > 600
        link.click()
        page.locator(".links [aria-current=page]", has_text=name).wait_for()
    page.get_by_role("link", name="Diagram", exact=True).click()
    # Text is large enough to read without zooming first.
    assert page.locator(".node .title").first.bounding_box()["height"] > 12


@pytest.mark.parametrize("width", [375, 768])
def test_long_paths_stay_inside_the_form(page, shop, width: int) -> None:
    open_database(page)
    page.set_viewport_size({"width": width, "height": 800})
    page.get_by_role("link", name="Connections", exact=True).click()
    page.locator(".detail small").evaluate("e => e.textContent = 'x'.repeat(300)")
    assert page.locator(".detail").evaluate("e => e.scrollWidth <= e.clientWidth")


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
            ["--link","--link-soft"],["--nav-ink","--nav"],["--nav-muted","--nav"],["--nav-ink","--nav-on"],["--bad","--bad-soft"],["--warn","--warn-soft"]];
          return pairs.map(([a, b]) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
            return [a, b, (x + 0.05) / (y + 0.05)]; });
        }"""
    )
    assert [r for r in ratios if r[2] < 4.5] == []


def test_generators_are_sorted_and_explained(page, shop) -> None:
    open_database(page)
    page.get_by_role("link", name="Generate data").click()
    page.get_by_role("button", name="users", exact=True).click()
    pick = page.get_by_label("Generator for email")
    assert pick.locator("optgroup").first.get_attribute("label") == "People"
    assert "example domain" in (pick.get_attribute("title") or "")
    pick.select_option("company")
    page.get_by_text("A company name.").wait_for()

    page.get_by_label("Filter tables").fill("zzz")
    page.get_by_text("No table contains “zzz”.").wait_for()


def test_an_empty_list_of_runs_leads_on(page, shop) -> None:
    open_database(page)
    page.get_by_role("link", name="Runs", exact=True).click()
    page.get_by_role("main").get_by_role("link", name="Generate data").click()
    page.get_by_role("table", name="Preview of employees").wait_for()
