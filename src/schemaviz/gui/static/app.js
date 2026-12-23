import { ago, api, failure, h, number, plural, swap, tag } from "./ui.js";
import { connections } from "./connections.js";
import { diagram } from "./diagram.js";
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
const top = h("header", { class: "top" });

function route() {
  const [name, ...rest] = location.hash.replace(/^#\/?/, "").split("/");
  return { name: PAGES[name] ? name : "", rest: rest.map(decodeURIComponent) };
}

function themeButton() {
  const dark = () => (document.documentElement.dataset.theme ??
    (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
  const label = () => (dark() ? "Use light theme" : "Use dark theme");
  const button = h("button", { class: "btn small quiet", type: "button", onclick() {
    const next = dark() ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("sv:theme", next);
    button.textContent = label();
  } }, label());
  return button;
}

export function drawShell() {
  const { name } = route();
  const { connection, version } = app.state;
  swap(nav,
    h("div", { class: "brand" }, h("img", { src: "icon.svg", alt: "" }), "SchemaViz"),
    Object.entries(PAGES).map(([key, page]) =>
      h("a", { href: `#/${key}`, id: `nav-${key}`, "aria-current": key === name ? "page" : null }, page.title)),
    h("div", { class: "foot" }, themeButton(), h("span", { class: "muted" }, `Version ${version}`)));
  swap(top,
    h("span", { class: `dot ${connection ? "on" : ""}` }),
    connection
      ? [h("strong", null, connection.name),
        h("span", { class: "where muted" }, `${connection.description} · server ${connection.version}`),
        connection.production_signs.length > 0 && tag("looks like production, read-only", "bad"),
        h("span", { class: "grow" })]
      : h("span", { class: "muted" }, "Not connected"));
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
  return h("div", { class: "box scroll" }, h("table", { class: "data" },
    h("thead", null, h("tr", null, ["When", "Action", "Result", "Database"].map((t) => h("th", { scope: "col" }, t)),
      ["Rows", "Seed", "Time"].map((t) => h("th", { scope: "col", class: "num" }, t)))),
    h("tbody", null, entries.map((e) => h("tr", null,
      h("td", { title: e.at }, ago(e.at)), h("td", null, names[e.kind] ?? e.kind),
      h("td", null, tag(e.status, kinds[e.status]), e.message && h("div", { class: "muted" }, e.message)),
      h("td", null, e.target), h("td", { class: "num" }, number(e.rows)),
      h("td", { class: "num" }, e.kind === "verify" ? "" : e.seed), h("td", { class: "num" }, `${e.seconds} s`))))));
}

function overview(root) {
  const { connection, activity, profiles } = app.state;
  if (!connection) {
    swap(root, h("div", { class: "page stack" },
      h("div", { class: "stack" }, h("h1", null, "Test data that fits your schema"),
        h("p", { class: "muted" }, "Connect a development database. SchemaViz reads its tables and constraints, then generates rows that satisfy them."),
        h("div", { class: "row" }, h("a", { class: "btn primary", href: "#/connections/new" }, "Add a connection"))),
      profiles.length > 0 && [h("h2", null, "Saved connections"),
        h("ul", { class: "box" }, profiles.map((p) => h("li", null,
          h("a", { class: "item btn quiet", href: `#/connections/${p.id}` }, h("span", null, p.name),
            h("small", null, p.url_env ? `from ${p.url_env}` : p.dialect)))))],
      activity.length > 0 && [h("h2", null, "Recent runs"), activityTable(activity.slice(0, 5))]));
    return;
  }
  const { counts } = connection;
  const notes = app.schema.tables.flatMap((t) => t.notes.map((n) => [t.name, n]));
  swap(root, h("div", { class: "page stack" },
    h("h1", null, connection.database),
    h("dl", { class: "stats" }, [["Tables", counts.tables], ["Columns", counts.columns],
      ["Relationships", counts.relationships], ["Constraints", counts.constraints]].map(([label, value]) =>
      h("div", null, h("dt", null, label), h("dd", null, number(value))))),
    h("div", { class: "row" },
      h("a", { class: "btn primary", href: "#/generate" }, "Generate data"),
      h("a", { class: "btn", href: "#/diagram" }, "Open the diagram"),
      h("button", { class: "btn", type: "button", onclick: () => verifyDialog(() => draw()) }, "Verify constraints")),
    connection.production_signs.length > 0 && h("div", { class: "note bad" },
      h("p", null, "This looks like a production database, so SchemaViz will not write to it: ",
        connection.production_signs.join("; "), ".")),
    notes.length > 0 && h("section", { class: "stack" }, h("h2", null, "Worth knowing"),
      h("ul", { class: "note warn" }, notes.map(([t, n]) => h("li", null, h("code", null, t), ` ${n}`)))),
    h("section", { class: "stack" }, h("h2", null, "Recent runs"),
      activity.length ? activityTable(activity.slice(0, 6)) : h("p", { class: "muted" }, "Nothing yet. Exports, inserts and checks will be listed here."))));
}

function runs(root) {
  const { activity } = app.state;
  swap(root, h("div", { class: "page stack" }, h("h1", null, "Runs"),
    activity.length
      ? [h("p", { class: "muted" }, `The last ${plural(activity.length, "run")} on this computer.`), activityTable(activity)]
      : h("p", { class: "muted" }, "Nothing yet. Exports, inserts and checks will be listed here.")));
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
  swap(root, h("div", { class: "shell" }, nav, top, main));
  await draw();
})();
