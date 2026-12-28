import { ago, api, failure, h, icon, number, plural, swap, tag } from "./ui.js";
import { connections } from "./connections.js";
import { diagram, legend, stored } from "./diagram.js";
import { createDiagram } from "./erd.js";
import { explorer } from "./explorer.js";
import { verifyDialog } from "./runs.js";
import { workspace } from "./workspace.js";

export const app = { state: null, schema: null, generators: null };

export async function refresh() {
  const before = app.state?.connection;
  app.state = await api("state");
  const now = app.state.connection;
  if (before?.profile !== now?.profile) app.schema = null;
  if (now && !app.schema) app.schema = await api("schema");
}

const PAGES = {
  "": { title: "Overview", view: overview },
  connections: { title: "Connections", view: connections },
  schema: { title: "Schema", view: explorer, connected: true },
  diagram: { title: "Diagram", view: diagram, connected: true },
  generate: { title: "Generate", view: workspace, connected: true },
  runs: { title: "Runs", view: runs },
};

export const go = (path) => { location.hash = `#/${path}`; };

const main = h("main", { class: "main", id: "main", tabindex: "-1" });
const nav = h("nav", { class: "nav", "aria-label": "Main" });

function route() {
  const [name, ...rest] = location.hash.replace(/^#\/?/, "").split("/");
  return { name: PAGES[name] ? name : "", rest: rest.map(decodeURIComponent) };
}

function themeButton() {
  const dark = () => (document.documentElement.dataset.theme ??
    (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
  const label = () => (dark() ? "Use light theme" : "Use dark theme"); // on a narrow screen only the icon shows
  const content = () => [icon(dark() ? "sun" : "moon"), h("span", null, label())];
  const button = h("button", { class: "side-link", type: "button", "aria-label": label(), title: label(), onclick() {
    const next = dark() ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("sv:theme", next);
    button.replaceChildren(...content());
    button.setAttribute("aria-label", label());
    button.title = label();
  } }, content());
  return button;
}

export function drawShell() {
  const { name } = route();
  const { connection, version } = app.state;
  swap(nav,
    h("a", { class: "brand", href: "#/" }, h("img", { src: "icon.svg", alt: "" }), "SchemaViz"),
    h("div", { class: "links" }, Object.entries(PAGES).map(([key, page]) =>
      h("a", { class: "side-link", href: `#/${key}`, id: `nav-${key}`, "aria-current": key === name ? "page" : null }, icon(key || "overview"), page.title))),
    h("div", { class: "foot" },
      h("a", { class: "status", href: "#/connections" }, h("span", { class: `dot ${connection ? "on" : ""}` }),
        h("span", null, h("strong", null, connection ? connection.name : "Not connected"),
          connection && h("small", null, connection.file ? `${connection.dialect} schema file` : `${connection.dialect} ${connection.version}`))),
      themeButton(), h("small", null, `Version ${version}`)));
}

let leave = null;
async function draw() {
  leave?.();
  leave = null;
  const { name, rest } = route();
  const page = PAGES[name];
  document.title = `${page.title} · SchemaViz`;
  drawShell();
  if (page.connected && !app.state.connection) {
    swap(main, h("div", { class: "empty" }, h("h1", null, page.title),
      h("p", { class: "muted" }, "Connect to a database to use this page. SchemaViz reads its structure, not its rows."),
      h("a", { class: "btn primary", href: "#/connections" }, "Open connections")));
    return;
  }
  main.scrollTop = 0;
  try {
    leave = (await page.view(main, rest)) ?? null;
  } catch (error) {
    console.error(error);
    swap(main, h("div", { class: "page" }, failure({ message: error.message ?? String(error), suggestion: error.suggestion })));
  }
}

export function activityTable(entries) {
  const names = { generate: "Export files", apply: "Insert into database", verify: "Verify database" };
  const kinds = { done: "ok", failed: "bad", cancelled: "warn" };
  return h("div", { class: "box scroll", tabindex: "0", role: "region", "aria-label": "Runs" }, h("table", { class: "data" },
    h("thead", null, h("tr", null, ["When", "Action", "Result", "Database"].map((t) => h("th", { scope: "col" }, t)),
      ["Rows", "Seed", "Time"].map((t) => h("th", { scope: "col", class: "num" }, t)))),
    h("tbody", null, entries.map((e) => h("tr", null,
      h("td", { title: e.at }, ago(e.at)), h("td", null, names[e.kind] ?? e.kind),
      h("td", null, tag(e.status, kinds[e.status]), e.message && h("div", { class: "muted" }, e.message)),
      h("td", null, e.target), h("td", { class: "num" }, number(e.rows)),
      h("td", { class: "num" }, e.kind === "verify" ? "" : e.seed), h("td", { class: "num" }, `${e.seconds} s`))))));
}

/** One field for a URL or a file, which is all that most people need. */
function quickConnect() {
  const output = h("div");
  const input = h("input", { id: "quick", class: "mono", autocomplete: "off", spellcheck: "false",
    placeholder: "postgresql://user:password@localhost:5432/shop_dev" });
  const connect = h("button", { class: "btn primary", type: "submit" }, "Connect");
  const run = async (path, body) => {
    connect.disabled = true;
    swap(output, h("p", { class: "muted", role: "status" }, "Reading the schema…"));
    try {
      await api(path, body);
      app.schema = null;
      await refresh();
      go("diagram");
    } catch (error) { swap(output, failure(error)); }
    connect.disabled = false;
  };
  return h("form", { class: "quick", onsubmit: (e) => { e.preventDefault(); run("connections/quick", { text: input.value }); } },
    h("label", { for: "quick" }, "Database URL, SQLite file or SQL script"),
    h("div", { class: "joined" }, input, connect),
    h("p", { class: "muted" }, "Only the structure is read, not your rows. A password stays in memory and is never saved. No database at hand? Enter a script with CREATE TABLE, such as db/schema.sql."),
    output,
    h("div", { class: "row" }, h("button", { class: "btn", type: "button", onclick: () => run("connections/example", {}) }, "Try an example database"),
      h("a", { class: "btn quiet", href: "#/connections/new" }, "Add a connection step by step")));
}

function savedConnections(profiles) {
  const output = h("div");
  return [h("ul", { class: "cards" }, profiles.map((p) => h("li", null, h("button", { class: "card", type: "button", async onclick() {
    swap(output, h("p", { class: "muted", role: "status" }, `Connecting to ${p.name}…`));
    try {
      await api("connect", { id: p.id });
      app.schema = null;
      await refresh();
      go("diagram");
    } catch (error) { swap(output, failure(error), h("a", { class: "btn small", href: `#/connections/${p.id}` }, "Edit the connection")); }
  } }, h("strong", null, p.name), h("small", { class: "mono" }, p.url_env ? `$${p.url_env}` : p.file ? p.file : p.dialect === "sqlite" ? p.database : `${p.host || "localhost"}/${p.database}`))))), output];
}

/** A framed diagram for pages that are about something else. */
function diagramCard(schema, options = {}) {
  const erd = createDiagram(schema.tables, { wheel: false, columns: schema.tables.length > 14 ? "none" : "all", ...options });
  erd.inset.left = 24;
  erd.inset.right = 24;
  requestAnimationFrame(erd.fit);
  return { erd, element: h("div", { class: "stage framed" }, erd.element, legend(schema.tables)) };
}

async function welcome(root) {
  const { profiles, activity } = app.state;
  app.example ??= await api("example");
  // One table and its relatives stay readable next to the text.
  const { tables } = app.example, { foreign_keys: links } = tables.find((t) => t.name === "orders");
  const part = tables.filter((t) => t.name === "orders" || links.some((fk) => fk.table === t.name) ||
    t.foreign_keys.some((fk) => fk.table === "orders"));
  const { erd, element } = diagramCard({ tables: part }, { selected: "orders" });
  swap(root, h("div", { class: "welcome" },
    h("div", { class: "intro stack" },
      h("h1", null, "See your schema.", h("br"), "Fill it with data that fits."),
      h("p", { class: "lead" }, "Connect a development database to get its relationship diagram, then generate rows that satisfy every key and constraint."),
      quickConnect(),
      profiles.length > 0 && h("section", { class: "stack tight" }, h("h2", null, "Saved connections"), savedConnections(profiles)),
      activity.length > 0 && h("p", null, h("a", { href: "#/runs" }, "Recent runs"))),
    h("figure", null, element, h("figcaption", { class: "muted" }, "Part of the example database. Select a table to follow its relationships."))));
  return erd.destroy;
}

function overview(root) {
  const { connection, activity } = app.state;
  if (!connection) return welcome(root);
  const { counts } = connection;
  const notes = app.schema.tables.flatMap((t) => t.notes.map((n) => [t.name, n]));
  const { data } = stored(connection.profile);
  const card = app.schema.tables.length > 0 && diagramCard(app.schema, { stored: data,
    onselect: (name) => { if (name) go(`diagram/${encodeURIComponent(name)}`); } });
  swap(root, h("div", { class: "page wide stack" },
    h("header", { class: "row spread" },
      h("div", null, h("h1", null, connection.name), h("p", { class: "muted" }, connection.file ? `${connection.description} · schema file` : `${connection.description} · server ${connection.version}`)),
      h("div", { class: "row" },
        !connection.file && h("button", { class: "btn", type: "button", onclick: () => verifyDialog(() => draw()) }, "Verify constraints"),
        h("a", { class: "btn primary", href: "#/generate" }, "Generate data"))),
    connection.production_signs.length > 0 && h("div", { class: "note bad" },
      h("p", null, "This looks like a production database, so SchemaViz will not write to it: ",
        connection.production_signs.join("; "), ".")),
    h("dl", { class: "stats" }, [["Tables", counts.tables], ["Columns", counts.columns],
      ["Relationships", counts.relationships], ["Constraints", counts.constraints]].map(([label, value]) =>
      h("div", null, h("dt", null, label), h("dd", null, number(value))))),
    card ? h("section", { class: "stack tight" }, h("div", { class: "row spread" }, h("h2", null, "Relationships"),
      h("a", { class: "btn small", href: "#/diagram" }, "Open the diagram")), card.element)
      : h("p", { class: "note" }, "This schema has no tables. Run your migrations, or choose another schema in the connection."),
    notes.length > 0 && h("section", { class: "stack tight" }, h("h2", null, "Worth knowing"),
      h("ul", { class: "note warn" }, notes.map(([t, n]) => h("li", null, h("code", null, t), ` ${n}`)))),
    h("section", { class: "stack tight" }, h("h2", null, "Recent runs"),
      activity.length ? activityTable(activity.slice(0, 5)) : h("p", { class: "muted" }, "Nothing yet. Exports, inserts and checks will be listed here."))));
  return card ? card.erd.destroy : null;
}

function runs(root) {
  const { activity } = app.state;
  swap(root, h("div", { class: "page stack" }, h("h1", null, "Runs"),
    activity.length
      ? [h("p", { class: "muted" }, `The last ${plural(activity.length, "run")} on this computer.`), activityTable(activity)]
      : [h("p", { class: "muted" }, "Nothing yet. Exports, inserts and checks will be listed here."),
        h("div", { class: "actions" }, h("a", { class: "btn primary", href: "#/generate" }, "Generate data"))]));
}

window.addEventListener("hashchange", async () => { await draw(); main.focus({ preventScroll: true }); });

(async () => {
  const root = document.getElementById("app");
  try {
    await refresh();
    app.generators = await api("generators");
  } catch (error) {
    swap(root, h("div", { class: "empty" }, h("h1", null, "SchemaViz"), failure(error)));
    return;
  }
  swap(root, h("div", { class: "shell" }, nav, main));
  await draw();
})();
