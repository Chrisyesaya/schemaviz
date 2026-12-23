import { h, plural, s, swap } from "./ui.js";
import { app, go } from "./app.js";

const WIDTH = 248, HEAD = 30, ROW = 21, GAP_X = 120, GAP_Y = 28;
const options = { columns: "all" };
const positions = new Map(); // table name -> {x, y}; survives page changes

const shown = (table) => (options.columns === "all" ? table.columns
  : options.columns === "keys" ? table.columns.filter((c) => c.primary || c.references.length || c.unique) : []);
const height = (table) => HEAD + shown(table).length * ROW + (shown(table).length ? 6 : 0);

/** Place parents to the left of their children, then reduce crossings. */
function layout(tables) {
  const byName = new Map(tables.map((t) => [t.name, t]));
  const level = new Map(), visiting = new Set();
  const depth = (name) => {
    if (level.has(name)) return level.get(name);
    if (visiting.has(name)) return -1; // closes a cycle
    visiting.add(name);
    let result = 0;
    for (const fk of byName.get(name).foreign_keys) {
      if (fk.table !== name && byName.has(fk.table)) result = Math.max(result, depth(fk.table) + 1);
    }
    visiting.delete(name);
    level.set(name, result);
    return result;
  };
  const linked = new Set(tables.flatMap((t) => t.foreign_keys.flatMap((fk) => (byName.has(fk.table) ? [t.name, fk.table] : []))));
  const layers = [];
  for (const t of tables) if (linked.has(t.name)) (layers[depth(t.name)] ??= []).push(t);
  const perColumn = Math.max(9, Math.ceil(Math.sqrt(linked.size) * 1.4));
  const columns = layers.filter(Boolean).flatMap((layer) => {
    const parts = [];
    for (let i = 0; i < layer.length; i += perColumn) parts.push(layer.slice(i, i + perColumn));
    return parts;
  });
  const neighbours = new Map(tables.map((t) => [t.name, new Set()]));
  for (const t of tables) for (const fk of t.foreign_keys) {
    if (byName.has(fk.table)) { neighbours.get(t.name).add(fk.table); neighbours.get(fk.table).add(t.name); }
  }
  const place = () => {
    const tallest = Math.max(0, ...columns.map((c) => c.reduce((sum, t) => sum + height(t) + GAP_Y, 0)));
    columns.forEach((column, i) => {
      let y = (tallest - column.reduce((sum, t) => sum + height(t) + GAP_Y, 0)) / 2;
      for (const t of column) { positions.set(t.name, { x: i * (WIDTH + GAP_X), y }); y += height(t) + GAP_Y; }
    });
    return tallest;
  };
  let bottom = place();
  for (let sweep = 0; sweep < 6; sweep++) {
    const middle = (name) => positions.get(name).y + height(byName.get(name)) / 2;
    for (const column of columns) {
      const weight = new Map(column.map((t) => {
        const others = [...neighbours.get(t.name)].filter((n) => n !== t.name);
        return [t, others.length ? others.reduce((sum, n) => sum + middle(n), 0) / others.length : middle(t.name)];
      }));
      column.sort((a, b) => weight.get(a) - weight.get(b));
    }
    bottom = place();
  }
  // Tables without relationships go below, in rows.
  const alone = tables.filter((t) => !linked.has(t.name));
  const perRow = Math.max(3, columns.length);
  let y = bottom ? bottom + 30 : 0;
  for (let i = 0; i < alone.length; i += perRow) {
    const line = alone.slice(i, i + perRow);
    line.forEach((t, j) => positions.set(t.name, { x: j * (WIDTH + GAP_X), y }));
    y += Math.max(...line.map(height)) + GAP_Y;
  }
}

const clip = (text, length) => (text.length > length ? `${text.slice(0, length - 1)}…` : text);

export function diagram(root, [focus]) {
  const { tables } = app.schema;
  const byName = new Map(tables.map((t) => [t.name, t]));
  if (tables.some((t) => !positions.has(t.name))) { positions.clear(); layout(tables); }
  let selected = byName.has(focus) ? focus : null, lines = [];
  const view = { x: 0, y: 0, k: 1 };
  const edges = s("g"), nodes = s("g"), world = s("g", null, edges, nodes);
  const canvas = s("svg", { class: "canvas", tabindex: "0", role: "application",
    "aria-label": "Relationship diagram. Arrow keys move, plus and minus zoom, 0 fits everything. Tab goes through the tables." }, world);
  const summary = h("span", { class: "muted" });

  const apply = () => world.setAttribute("transform", `translate(${view.x} ${view.y}) scale(${view.k})`);
  const box = () => canvas.getBoundingClientRect();

  function zoom(factor, cx = box().width / 2, cy = box().height / 2) {
    const k = Math.min(2.5, Math.max(0.12, view.k * factor));
    view.x = cx - ((cx - view.x) * k) / view.k;
    view.y = cy - ((cy - view.y) * k) / view.k;
    view.k = k;
    apply();
  }
  function fit() {
    const all = tables.map((t) => ({ ...positions.get(t.name), h: height(t) }));
    if (!all.length) return;
    const x0 = Math.min(...all.map((p) => p.x)) - 46, y0 = Math.min(...all.map((p) => p.y));
    const w = Math.max(...all.map((p) => p.x + WIDTH)) + 46 - x0, t = Math.max(...all.map((p) => p.y + p.h)) - y0;
    const { width, height: tall } = box();
    view.k = Math.min(1.15, (width - 40) / w, (tall - 40) / t);
    view.x = (width - w * view.k) / 2 - x0 * view.k;
    view.y = (tall - t * view.k) / 2 - y0 * view.k;
    apply();
  }
  function center(name) {
    const p = positions.get(name), { width, height: tall } = box();
    view.k = Math.max(view.k, 0.85);
    view.x = width / 2 - (p.x + WIDTH / 2) * view.k;
    view.y = tall / 2 - (p.y + height(byName.get(name)) / 2) * view.k;
    apply();
  }

  const anchor = (table, column) => {
    const index = shown(table).findIndex((c) => c.name === column);
    return positions.get(table.name).y + (index < 0 ? HEAD / 2 : HEAD + 3 + index * ROW + ROW / 2);
  };

  function edge(table, fk) {
    const parent = byName.get(fk.table);
    if (!parent) return null;
    const a = positions.get(table.name), b = positions.get(parent.name);
    const y1 = anchor(table, fk.columns[0]), y2 = anchor(parent, fk.ref_columns[0]);
    const self = parent === table;
    // Leave through the sides that face each other.
    const left = !self && b.x + WIDTH / 2 < a.x + WIDTH / 2;
    const d1 = left ? -1 : 1, d2 = self || !left && Math.abs(b.x - a.x) < WIDTH / 2 ? 1 : left ? 1 : -1;
    const x1 = d1 < 0 ? a.x : a.x + WIDTH, x2 = d2 < 0 ? b.x : b.x + WIDTH;
    const bend = self || d1 === d2 ? 46 : Math.max(38, Math.abs(x2 - x1) / 2);
    const touches = selected === table.name || selected === parent.name;
    const many = fk.one_to_one
      ? `M${x1 + 9 * d1} ${y1 - 5}v10` : `M${x1} ${y1 - 6}L${x1 + 11 * d1} ${y1}L${x1} ${y1 + 6}`;
    const text = `${table.name}.${fk.columns.join(", ")} → ${parent.name}: ${fk.one_to_one ? "at most one" : "any number"} per parent, ${fk.optional ? "optional" : "required"}`;
    return s("g", { class: `edge ${touches ? "on" : selected ? "dim" : ""} ${fk.optional ? "optional" : ""}` }, s("title", null, text),
      s("path", { d: `M${x1} ${y1}C${x1 + bend * d1} ${y1} ${x2 + bend * d2} ${y2} ${x2} ${y2}` }),
      s("path", { class: "open", d: many, fill: "none" }),
      fk.optional ? s("circle", { class: "open", cx: x2 + 9 * d2, cy: y2, r: 4 }) : s("path", { class: "open", d: `M${x2 + 8 * d2} ${y2 - 5}v10` }));
  }

  function node(table) {
    const p = positions.get(table.name), columns = shown(table), tall = height(table);
    const near = !selected || selected === table.name || table.foreign_keys.some((fk) => fk.table === selected) ||
      byName.get(selected).foreign_keys.some((fk) => fk.table === table.name);
    return s("g", { class: `node ${selected === table.name ? "on" : ""} ${near ? "" : "dim"}`, id: `n-${table.name}`, "data-name": table.name,
      transform: `translate(${p.x} ${p.y})`, tabindex: "0", role: "button",
      "aria-label": `${table.name}, ${plural(table.columns.length, "column")}, ${plural(table.foreign_keys.length, "reference")}`,
      onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(table.name); } },
      ondblclick: () => go(`schema/${encodeURIComponent(table.name)}`) },
    s("title", null, table.name),
    s("rect", { class: "body", width: WIDTH, height: tall, rx: 6 }),
    s("path", { d: `M1 7a6 6 0 0 1 6 -6h${WIDTH - 14}a6 6 0 0 1 6 6v${HEAD - 8}h${-(WIDTH - 2)}z`, fill: "var(--sunken)" }),
    s("text", { class: "title", x: 10, y: 20 }, clip(table.name, 30)),
    columns.map((c, i) => {
      const y = HEAD + 3 + i * ROW + 14.5;
      return [s("text", { class: c.primary ? "pk" : "fk", x: 10, y }, c.primary ? "PK" : c.references.length ? "FK" : ""),
        s("text", { x: 32, y }, clip(c.name, 18)),
        s("text", { class: "type", x: WIDTH - 10, y, "text-anchor": "end" }, clip(c.type.toLowerCase(), 13))];
    }));
  }

  /** Redraw one table and its own lines, which keeps dragging smooth in large schemas. */
  function moveTable(name) {
    const { x, y } = positions.get(name);
    document.getElementById(`n-${name}`).setAttribute("transform", `translate(${x} ${y})`);
    for (const line of lines) {
      if (line.table.name !== name && line.fk.table !== name) continue;
      const next = edge(line.table, line.fk);
      line.element.replaceWith(next);
      line.element = next;
    }
  }
  function draw() {
    lines = tables.flatMap((t) => t.foreign_keys.filter((fk) => byName.has(fk.table)).map((fk) => ({ table: t, fk, element: edge(t, fk) })));
    swap(edges, lines.map((line) => line.element));
    swap(nodes, tables.map(node));
    const t = selected && byName.get(selected);
    swap(summary, t ? [h("a", { class: "linkish mono", href: `#/schema/${encodeURIComponent(selected)}` }, selected),
      ` ${plural(t.foreign_keys.length, "reference")}, used by ${plural(tables.filter((o) => o.foreign_keys.some((fk) => fk.table === selected)).length, "table")}`]
      : `${plural(tables.length, "table")}. Select one to follow its relationships.`);
  }
  function select(name) { selected = selected === name ? null : name; draw(); }

  // One gesture handler: dragging a table moves it, dragging the background moves the view.
  canvas.addEventListener("pointerdown", (down) => {
    if (down.button !== 0) return;
    const name = down.target.closest(".node")?.dataset.name;
    const start = name ? { ...positions.get(name) } : { x: view.x, y: view.y };
    let moved = false;
    canvas.setPointerCapture(down.pointerId);
    const move = (e) => {
      const dx = e.clientX - down.clientX, dy = e.clientY - down.clientY;
      if (!moved && Math.hypot(dx, dy) < 4) return;
      moved = true;
      canvas.classList.add("moving");
      if (name) { positions.set(name, { x: start.x + dx / view.k, y: start.y + dy / view.k }); moveTable(name); }
      else { view.x = start.x + dx; view.y = start.y + dy; apply(); }
    };
    const up = () => {
      canvas.removeEventListener("pointermove", move);
      canvas.removeEventListener("pointerup", up);
      canvas.removeEventListener("pointercancel", up);
      canvas.classList.remove("moving");
      if (moved) return;
      if (name) select(name); else if (selected) select(selected);
    };
    canvas.addEventListener("pointermove", move);
    canvas.addEventListener("pointerup", up);
    canvas.addEventListener("pointercancel", up);
  });
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const { left, top } = box();
    if (e.ctrlKey || !e.shiftKey) zoom(Math.exp(-e.deltaY * 0.0015), e.clientX - left, e.clientY - top);
    else { view.x -= e.deltaY; apply(); }
  }, { passive: false });
  canvas.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: [60, 0], ArrowRight: [-60, 0], ArrowUp: [0, 60], ArrowDown: [0, -60] }[e.key];
    if (step) { view.x += step[0]; view.y += step[1]; apply(); }
    else if (e.key === "+" || e.key === "=") zoom(1.2);
    else if (e.key === "-") zoom(1 / 1.2);
    else if (e.key === "0") fit();
    else if (e.key === "Escape" && selected) select(selected);
    else return;
    e.preventDefault();
  });

  const find = (text) => tables.find((t) => t.name.toLowerCase() === text) ?? tables.find((t) => t.name.toLowerCase().includes(text));
  const search = h("input", { type: "search", id: "diagram-search", list: "diagram-tables", placeholder: "Find a table", "aria-label": "Find a table",
    onchange: (e) => {
      const hit = find(e.target.value.toLowerCase().trim());
      if (!e.target.value) return;
      if (hit) { selected = hit.name; draw(); center(hit.name); } else swap(summary, `No table contains “${e.target.value}”.`);
    } });

  swap(root, h("div", { class: "fill" },
    h("div", { class: "bar" },
      h("div", null, search), h("datalist", { id: "diagram-tables" }, tables.map((t) => h("option", { value: t.name }))),
      h("select", { id: "diagram-columns", "aria-label": "Columns shown", onchange: (e) => { options.columns = e.target.value; layout(tables); draw(); fit(); } },
        [["all", "All columns"], ["keys", "Only keys"], ["none", "Only names"]].map(([key, text]) =>
          h("option", { value: key, selected: key === options.columns }, text))),
      summary, h("span", { class: "grow" }),
      h("button", { class: "btn small", type: "button", "aria-label": "Zoom out", onclick: () => zoom(1 / 1.25) }, "−"),
      h("button", { class: "btn small", type: "button", "aria-label": "Zoom in", onclick: () => zoom(1.25) }, "+"),
      h("button", { class: "btn small", type: "button", onclick: fit }, "Fit"),
      h("button", { class: "btn small", type: "button", onclick: () => { positions.clear(); layout(tables); draw(); fit(); } }, "Arrange")),
    canvas));
  document.getElementById("diagram-columns").style.width = "auto";
  draw();
  fit();
  if (selected) center(selected);
}
