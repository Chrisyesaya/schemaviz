import { api, h, icon, plural, save, swap, tag } from "./ui.js";
import { app, go } from "./app.js";
import { createDiagram, minimap, ROLES, roles } from "./erd.js";
import { keyTags } from "./explorer.js";

const LARGE = 40;
const memory = { columns: null, profile: null };

export function stored(profile) {
  const key = `sv:diagram:${profile}`;
  let data = {};
  try { data = JSON.parse(localStorage.getItem(key)) ?? {}; } catch { /* start over */ }
  return { data, onmove: (mode, positions) => { data[mode] = positions; localStorage.setItem(key, JSON.stringify(data)); } };
}

export function legend(tables) {
  const used = new Set(roles(tables).values());
  return h("ul", { class: "legend" }, Object.entries(ROLES).filter(([key]) => used.has(key)).map(([key, [name, help]]) =>
    h("li", { title: help }, h("span", { class: `swatch ${key}` }), name)));
}

export function diagram(root, [focus]) {
  const { tables } = app.schema, { connection } = app.state;
  if (!tables.length) { go("schema"); return null; }
  if (memory.profile !== connection.profile) Object.assign(memory, { profile: connection.profile, columns: tables.length > LARGE ? "keys" : "all" });
  const byName = new Map(tables.map((t) => [t.name, t]));
  const { data, onmove } = stored(connection.profile);
  let related = false;

  const panel = h("aside", { class: "inspector", "aria-label": "Selected table", hidden: true });
  const erd = createDiagram(tables, { columns: memory.columns, stored: data, onmove, selected: byName.has(focus) ? focus : null,
    onselect: () => { if (related && !erd.selected) showRelated(false); drawPanel(280); }, onopen: (name) => go(`schema/${encodeURIComponent(name)}`) });

  const family = (name) => new Set([name, ...byName.get(name).foreign_keys.map((fk) => fk.table).filter((n) => byName.has(n)),
    ...tables.filter((t) => t.foreign_keys.some((fk) => fk.table === name)).map((t) => t.name)]);
  function showRelated(on) { related = on; erd.only(on ? family(erd.selected) : null); drawPanel(); if (!on && erd.selected) erd.center(erd.selected); }
  function visit(name) {
    erd.select(name);
    if (related) showRelated(true); else erd.center(name);
    drawPanel();
  }

  let later = 0;
  /** The view waits for a possible second click, so that a double click meets the same table. */
  function drawPanel(delay = 0) {
    const t = byName.get(erd.selected);
    const opened = panel.hidden === Boolean(t);
    panel.hidden = !t;
    // On a narrow screen the panel lies at the bottom instead.
    erd.inset.right = t && innerWidth > 860 ? 336 : 30;
    const reveal = () => erd.reveal(erd.selected && family(erd.selected));
    clearTimeout(later);
    if (opened && delay && t) later = setTimeout(reveal, delay); else if (opened) reveal();
    if (!t) return;
    const link = (name) => (byName.has(name) ? h("button", { class: "linkish mono", type: "button", onclick: () => visit(name) }, name) : h("code", null, name));
    const incoming = tables.flatMap((o) => o.foreign_keys.filter((fk) => fk.table === t.name).map((fk) => [o.name, fk]));
    swap(panel,
      h("div", { class: "row spread" }, h("h2", { class: "mono" }, t.name),
        h("button", { class: "btn quiet small", type: "button", "aria-label": "Close the details", onclick: () => erd.clear() }, icon("close"))),
      h("label", { class: "check" }, h("input", { type: "checkbox", id: "only-related", checked: related, onchange: (e) => showRelated(e.target.checked) }), "Show only related tables"),
      h("ul", { class: "columns" }, t.columns.map((c) => h("li", null, h("span", { class: "mono" }, c.name), keyTags(c), h("span", { class: "mono muted" }, c.type.toLowerCase())))),
      t.foreign_keys.length > 0 && h("section", null, h("h3", null, "References"), h("ul", null, t.foreign_keys.map((fk) =>
        h("li", null, link(fk.table), h("div", { class: "muted" }, `through ${fk.columns.join(", ")} `, tag(fk.one_to_one ? "at most one" : "many"), " ", tag(fk.optional ? "optional" : "required")))))),
      incoming.length > 0 && h("section", null, h("h3", null, "Referenced by"), h("ul", null, incoming.map(([name, fk]) =>
        h("li", null, link(name), h("div", { class: "muted" }, `through ${fk.columns.join(", ")}`))))),
      h("a", { class: "btn small", href: `#/schema/${encodeURIComponent(t.name)}` }, "All details"));
  }

  // -- saving
  const name = connection.database.replace(/[^\w.-]+/g, "_").replace(/\.\w+$/, "") || "diagram";
  async function exportAs(format) {
    if (format === "mermaid") { save(`${name}.mmd`, (await api("mermaid")).text, "text/plain"); return; }
    const { text, width, height } = erd.picture();
    if (format === "svg") { save(`${name}.svg`, text, "image/svg+xml"); return; }
    const image = new Image();
    image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(text)}`;
    await image.decode();
    const scale = Math.min(2, 8000 / Math.max(width, height)); // browsers limit the size of a canvas
    const sheet = h("canvas", { width: Math.round(width * scale), height: Math.round(height * scale) });
    sheet.getContext("2d").drawImage(image, 0, 0, sheet.width, sheet.height);
    save(`${name}.png`, await new Promise((resolve) => { sheet.toBlob(resolve); }), "image/png");
  }

  const find = (text) => tables.find((t) => t.name.toLowerCase() === text) ?? tables.find((t) => t.name.toLowerCase().includes(text));
  const missing = h("span", { class: "muted", role: "status" });
  const search = h("input", { type: "search", id: "diagram-search", list: "diagram-tables", placeholder: "Find a table", "aria-label": "Find a table",
    onchange: (e) => {
      const text = e.target.value.toLowerCase().trim(), hit = text && find(text);
      missing.textContent = text && !hit ? `No table contains “${text}”.` : "";
      if (hit) { if (related) showRelated(false); visit(hit.name); }
    } });

  swap(root, h("h1", { class: "unseen" }, "Diagram"), h("div", { class: "fill" },
    h("div", { class: "bar" },
      h("div", { class: "find" }, icon("search"), search), h("datalist", { id: "diagram-tables" }, tables.map((t) => h("option", { value: t.name }))),
      h("select", { class: "auto", id: "diagram-columns", "aria-label": "Columns shown", onchange: (e) => { memory.columns = e.target.value; erd.setColumns(e.target.value); } },
        [["all", "All columns"], ["keys", "Only keys"], ["none", "Only names"]].map(([key, text]) => h("option", { value: key, selected: key === memory.columns }, text))),
      h("span", { class: "muted" }, `${plural(tables.length, "table")}, ${plural(connection.counts.relationships, "relationship")}`), missing,
      h("div", { class: "group" },
        h("select", { class: "auto", id: "diagram-save", "aria-label": "Save the diagram", onchange: (e) => { exportAs(e.target.value); e.target.value = ""; } },
          h("option", { value: "" }, "Save as…"), [["png", "PNG image"], ["svg", "SVG image"], ["mermaid", "Mermaid text"]].map(([key, text]) => h("option", { value: key }, text))),
        h("button", { class: "btn", type: "button", title: "Forget manual positions", onclick: () => erd.reset() }, "Arrange"),
        h("a", { class: "btn primary", href: "#/generate" }, "Generate data"))),
    h("div", { class: "stage" }, erd.element, h("div", { class: "dock" },
      h("div", { class: "zoom", role: "group", "aria-label": "Zoom" },
        h("button", { class: "btn", type: "button", "aria-label": "Zoom in", onclick: () => erd.zoom(1.25) }, icon("plus")),
        h("button", { class: "btn", type: "button", "aria-label": "Zoom out", onclick: () => erd.zoom(1 / 1.25) }, icon("minus")),
        h("button", { class: "btn", type: "button", "aria-label": "Fit everything", title: "Fit everything", onclick: erd.fit }, icon("fit"))),
      legend(tables)),
      tables.length > 12 && minimap(erd), panel)));
  erd.fit();
  drawPanel();
  if (erd.selected) erd.center(erd.selected);
  else if (innerWidth <= 860 && erd.view.k < 0.5) {
    // Everything at once is unreadable on a phone: start at the table with the most relationships.
    erd.center(tables.reduce((a, b) => (family(b.name).size > family(a.name).size ? b : a)).name);
  }
  return () => { clearTimeout(later); erd.destroy(); };
}
