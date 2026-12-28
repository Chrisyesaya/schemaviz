import { api, h, plural, swap, tag } from "./ui.js";
import { app, go } from "./app.js";

const memory = { search: "", filter: "all" };
const FILTERS = [["all", "All tables"], ["links", "With references"], ["checks", "With CHECK constraints"],
  ["notes", "With limitations"]];

export const keyTags = (c) => h("span", { class: "tags" }, c.primary && tag("PK", "pk"),
  c.references.length > 0 && tag("FK", "fk"), c.unique && !c.primary && tag("UQ", "uq"));

export function explorer(root, [selected]) {
  const { tables, notes } = app.schema;
  if (!tables.length) {
    swap(root, h("div", { class: "empty" }, h("h1", null, "No tables"),
      h("p", { class: "muted" }, "This schema is empty. Run your migrations, or choose another schema in the connection."),
      h("a", { class: "btn", href: "#/connections" }, "Open connections")));
    return;
  }
  const list = h("div", { class: "list" });
  const detail = h("div", { class: "detail" });

  function visible() {
    const words = memory.search.toLowerCase().trim();
    return tables.filter((t) => {
      if (memory.filter === "links" && !t.foreign_keys.length) return false;
      if (memory.filter === "checks" && !t.checks.length) return false;
      if (memory.filter === "notes" && !t.notes.length) return false;
      return !words || t.name.toLowerCase().includes(words) ||
        t.columns.some((c) => c.name.toLowerCase().includes(words) || c.type.toLowerCase().includes(words));
    });
  }

  function drawList() {
    const found = visible();
    const current = tables.find((t) => t.name === selected) ?? found[0];
    swap(list, found.length ? found.map((t) => h("button", { class: "item", type: "button", id: `t-${t.name}`,
      "aria-current": t === current ? "true" : null, onclick: () => go(`schema/${encodeURIComponent(t.name)}`) },
    h("span", { class: "mono" }, t.name), h("small", null, plural(t.columns.length, "column"))))
      : h("p", { class: "muted note" }, "No table matches."));
    if (current) swap(detail, describe(current, tables, memory.search.toLowerCase().trim()));
  }

  swap(root, h("div", { class: "split" },
    h("div", { class: "side" },
      h("div", { class: "tools" },
        h("input", { type: "search", id: "schema-search", "aria-label": "Search tables, columns and types", placeholder: "Search tables, columns, types",
          value: memory.search, oninput: (e) => { memory.search = e.target.value; drawList(); } }),
        h("select", { "aria-label": "Filter tables", onchange: (e) => { memory.filter = e.target.value; drawList(); } },
          FILTERS.map(([key, text]) => h("option", { value: key, selected: key === memory.filter }, text))),
        h("button", { class: "btn small", type: "button", async onclick(e) {
          e.target.disabled = true;
          app.schema = await api("schema", { refresh: true });
          explorer(root, [selected]);
        } }, "Read the schema again")),
      list),
    detail));
  drawList();
  if (notes.length) detail.append(h("div", { class: "note" }, notes));
}

function describe(table, tables, words) {
  const open = (name) => (tables.some((t) => t.name === name)
    ? h("a", { class: "linkish mono", href: `#/schema/${encodeURIComponent(name)}` }, name) : h("code", null, name));
  const incoming = tables.flatMap((t) => t.foreign_keys.filter((fk) => fk.table === table.name).map((fk) => [t.name, fk]));
  return h("div", { class: "stack" },
    h("div", { class: "row spread" }, h("h1", { class: "mono" }, table.name),
      h("a", { class: "btn small", href: `#/diagram/${encodeURIComponent(table.name)}` }, "Show in diagram")),
    table.notes.length > 0 && h("ul", { class: "note warn" }, table.notes.map((n) => h("li", null, n))),
    h("div", { class: "box scroll", tabindex: "0", role: "region", "aria-label": `Columns of ${table.name}` }, h("table", { class: "data" },
      h("thead", null, h("tr", null, ["Column", "Type", "Key", "Empty allowed", "Filled by", "References"].map((t) => h("th", { scope: "col" }, t)))),
      h("tbody", null, table.columns.map((c) => h("tr", null,
        h("td", { class: "mono" }, words && c.name.toLowerCase().includes(words) ? h("strong", null, c.name) : c.name),
        h("td", { class: "mono muted" }, c.values.length ? `${c.type} (${c.values.join(", ")})` : c.type), h("td", null, keyTags(c)),
        h("td", null, c.nullable ? "yes" : "no"), h("td", null, c.filled_by),
        h("td", { class: "mono" }, c.references.join(", "))))))),
    table.foreign_keys.length > 0 && section("References", table.foreign_keys.map((fk) =>
      [h("code", null, fk.columns.join(", ")), " → ", open(fk.table), ` (${fk.ref_columns.join(", ")})`,
        fk.optional && [" ", tag("optional")], fk.one_to_one && [" ", tag("one to one")]])),
    incoming.length > 0 && section("Referenced by", incoming.map(([name, fk]) => [open(name), ` (${fk.columns.join(", ")})`])),
    table.unique_keys.length > 0 && section("Unique", table.unique_keys.map((k) => h("code", null, k.columns.join(", ")))),
    table.checks.length > 0 && section("CHECK constraints", table.checks.map((c) =>
      [c.name && h("span", { class: "muted" }, `${c.name}: `), h("code", null, c.sql)])));
}

const section = (title, items) => h("section", null, h("h2", null, title), h("ul", null, items.map((i) => h("li", null, i))));
