import { api, dialog, failure, field, h, note, number, patch, plural, size, swap, tag } from "./ui.js";
import { app } from "./app.js";
import { keyTags } from "./explorer.js";
import { follow, reportView, verifyDialog } from "./runs.js";

const LOCALES = ["en_US", "en_GB", "id_ID", "de_DE", "fr_FR", "es_ES", "it_IT", "nl_NL", "pt_BR", "ja_JP", "en_IN"];
const AUTO_PREVIEW = 20_000;
const fresh = () => ({ generation: { seed: 42, locale: "en_US", default_count: 100, batch_size: 1000, start: "2024-01-01", end: "2026-01-01" }, tables: {}, include: "all" });

function load() {
  try {
    const stored = JSON.parse(localStorage.getItem(`sv:settings:${app.state.connection.profile}`));
    return merge(stored);
  } catch { return fresh(); }
}
function merge(data) {
  const base = fresh();
  const known = new Set(app.schema.tables.map((t) => t.name));
  const result = { ...base, ...data, generation: { ...base.generation, ...data?.generation }, tables: { ...data?.tables } };
  // The schema may have changed since the settings were stored.
  for (const name of Object.keys(result.tables)) if (!known.has(name)) delete result.tables[name];
  if (Array.isArray(result.include)) result.include = result.include.filter((n) => known.has(n));
  if (result.include === "listed") result.include = Object.keys(result.tables);
  for (const key of ["start", "end"]) result.generation[key] = String(result.generation[key]).slice(0, 10);
  return result;
}

/** Text of an input to a value: numbers stay numbers, lists are separated by commas. */
const LISTS = new Set(["values", "weights"]);
const scalar = (text) => (/^-?\d+(\.\d+)?$/.test(text) ? Number(text) : text);
const parse = (key, text) => (LISTS.has(key) ? text.split(",").map((t) => t.trim()).filter(Boolean).map(scalar) : scalar(text.trim()));
const print = (value) => (Array.isArray(value) ? value.join(", ") : value ?? "");

export function workspace(root) {
  const { tables } = app.schema;
  const specs = new Map(app.generators.generators.map((g) => [g.name, g]));
  let settings = load();
  let plan = null, problem = null, preview = null, previewError = null, previewStale = true;
  let current = tables[0]?.name, tab = "preview", shownTable = null, version = 0, timer = 0, alive = true, filter = "", forced = false;

  if (!tables.length) { swap(root, h("div", { class: "empty" }, h("h1", null, "Generate"), h("p", { class: "muted" }, "This schema has no tables."))); return; }

  const bar = h("div", { class: "bar" }), list = h("div", { class: "list panel" }), cols = h("section", { class: "cols", "aria-label": "Column rules" });
  const tabs = h("div", { class: "tabs" }), panel = h("div", { class: "panel" });

  const included = (name) => settings.include === "all" || settings.include.includes(name);
  const rule = (table) => (settings.tables[table] ??= {});
  const columnRule = (table, column) => settings.tables[table]?.columns?.[column];

  function setColumn(table, column, value) {
    const columns = (rule(table).columns ??= {});
    if (value && Object.keys(value).length) columns[column] = value; else delete columns[column];
    changed();
  }
  function prune() {
    for (const [name, r] of Object.entries(settings.tables)) {
      if (r.columns && !Object.keys(r.columns).length) delete r.columns;
      if (!Object.keys(r).length) delete settings.tables[name];
    }
  }
  function changed(delay = 0) {
    prune();
    localStorage.setItem(`sv:settings:${app.state.connection.profile}`, JSON.stringify(settings));
    previewStale = true;
    clearTimeout(timer);
    timer = setTimeout(update, delay);
  }

  async function update() {
    const mine = ++version;
    try {
      const result = await api("plan", { settings });
      if (mine !== version || !alive) return;
      plan = result; problem = null;
    } catch (error) {
      if (mine !== version || !alive) return;
      problem = error;
    }
    // Show a problem, and return to the preview once it is solved.
    if (problem || !plan.ok) { if (tab === "preview") { tab = "plan"; forced = true; } } else if (forced) { tab = "preview"; forced = false; }
    drawTables(); drawColumns(); drawOutput(); drawBar();
    if (!problem && plan.ok && plan.total_rows <= AUTO_PREVIEW) await loadPreview();
  }
  async function loadPreview() {
    const mine = version;
    try {
      const result = await api("preview", { settings, limit: 25 });
      if (mine !== version || !alive) return;
      preview = result.tables; previewError = null; previewStale = false;
    } catch (error) {
      if (mine !== version || !alive) return;
      previewError = error;
    }
    drawOutput();
  }

  // -- toolbar -----------------------------------------------------------------
  function drawBar() {
    const g = settings.generation;
    const input = (key, props) => h("input", { id: `g-${key}`, value: g[key], onchange: (e) => {
      const isNumber = props.type === "number";
      if (e.target.value === "" || !e.target.checkValidity()) { e.target.reportValidity(); return; }
      g[key] = isNumber ? Number(e.target.value) : e.target.value;
      changed();
    }, ...props });
    const ready = plan?.ok && !problem;
    patch(bar,
      field("Seed", input("seed", { type: "number", step: "1" })),
      h("button", { class: "btn small", type: "button", id: "g-random", onclick: () => { g.seed = Math.floor(Math.random() * 1e6); changed(); } }, "New seed"),
      field("Rows per table", input("default_count", { type: "number", min: "0", step: "1" })),
      field("Locale", input("locale", { list: "locales" })), h("datalist", { id: "locales" }, LOCALES.map((l) => h("option", { value: l }))),
      field("Dates from", input("start", { type: "date", class: "date" })),
      field("to", input("end", { type: "date", class: "date" })),
      field("Batch", input("batch_size", { type: "number", min: "1", max: "100000", step: "1" })),
      h("div", { class: "group" }, h("button", { class: "btn", type: "button", id: "b-config", onclick: configuration }, "Configuration"),
      h("button", { class: "btn", type: "button", id: "b-export", disabled: !ready, onclick: exportFiles }, "Export files"),
      h("button", { class: "btn primary", type: "button", id: "b-insert", disabled: !ready, onclick: insert }, "Insert into database")));
  }

  // -- tables ------------------------------------------------------------------
  function toggle(name, on) {
    const names = new Set(settings.include === "all" ? tables.map((t) => t.name) : settings.include);
    if (on) names.add(name); else names.delete(name);
    settings.include = names.size === tables.length ? "all" : tables.map((t) => t.name).filter((n) => names.has(n));
    changed();
  }
  function drawTables() {
    const chosen = tables.filter((t) => included(t.name)).length;
    patch(list, tables.filter((t) => t.name.toLowerCase().includes(filter)).map((t) => {
      const on = included(t.name), planned = plan?.tables[t.name], needed = !on && planned;
      const own = settings.tables[t.name]?.count, existing = settings.tables[t.name]?.use_existing;
      const wanted = own ?? settings.generation.default_count;
      return h("div", { class: `pick ${t.name === current ? "on" : ""} ${on || needed ? "" : "off"}` },
        h("input", { type: "checkbox", id: `k-${t.name}`, checked: on, "aria-label": `Generate ${t.name}`, onchange: (e) => toggle(t.name, e.target.checked) }),
        h("button", { type: "button", id: `p-${t.name}`, title: t.name, "aria-current": t.name === current ? "true" : null,
          onclick: () => { current = t.name; shownTable = t.name; drawTables(); drawColumns(); drawOutput(); } }, t.name),
        existing ? tag("existing") : needed ? h("span", { title: "Another table references it" }, tag("needed", "fk"))
          : planned && planned.count < wanted ? h("span", { title: "Lowered: a unique key allows no more rows" }, tag(`max ${number(planned.count)}`, "warn")) : h("span"),
        h("input", { type: "number", min: "0", step: "1", id: `r-${t.name}`, value: existing ? "" : own ?? "", disabled: existing || !(on || needed),
          placeholder: String(settings.generation.default_count), "aria-label": `Rows for ${t.name}`, onchange: (e) => {
            if (!e.target.checkValidity()) { e.target.reportValidity(); return; }
            if (e.target.value === "") delete rule(t.name).count; else rule(t.name).count = Number(e.target.value);
            changed();
          } }));
    }));
    patch(tableTools, h("input", { type: "search", id: "ws-filter", value: filter, placeholder: "Filter tables", "aria-label": "Filter tables", oninput: (e) => { filter = e.target.value.toLowerCase().trim(); drawTables(); } }),
      h("div", { class: "row spread" }, h("span", { class: "muted" }, `${chosen} of ${tables.length} selected`),
        h("button", { class: "linkish", type: "button", id: "ws-all", onclick: () => { settings.include = chosen === tables.length ? [] : "all"; changed(); } },
          chosen === tables.length ? "Select none" : "Select all")));
  }
  const tableTools = h("div", { class: "tools" });

  // -- columns -----------------------------------------------------------------
  const automatic = (p, c) => {
    if (!p) return "Automatic";
    if (p.role === "foreign_key") return `Automatic (${c.references[0]?.split(".")[0] ?? "reference"} row)`;
    if (p.role === "identity") return "Automatic (assigned by the database)";
    if (p.role === "derived") return "Automatic (from the CHECK constraint)";
    if (p.role === "omitted") return `Automatic (${p.source})`;
    return `Automatic (${p.generator})`;
  };
  const REASONS = { check: "CHECK constraint", enum: "allowed values", name: "column name", type: "column type", config: "your rule", reference: "foreign key" };

  function drawColumns() {
    const table = tables.find((t) => t.name === current);
    const planned = plan?.tables[current];
    const existing = settings.tables[current]?.use_existing;
    const mode = h("label", { class: "check" }, h("input", { type: "checkbox", id: "use-existing", checked: Boolean(existing), onchange: (e) => {
      if (e.target.checked) rule(current).use_existing = true; else delete rule(current).use_existing;
      changed();
    } }), "Use the rows that are already in this table");
    patch(cols, h("div", { class: "head row spread" }, h("h2", { class: "mono" }, current), mode),
      existing ? h("p", { class: "muted head" }, "Other tables will reference existing rows. SchemaViz reads the key columns of this table.")
        : !planned && !problem ? h("p", { class: "muted head" }, "This table is not selected.")
          : h("table", { class: "data" },
            h("thead", null, h("tr", null, ["Column", "Filled with", "Options", "Empty %", "Because of"].map((t) => h("th", { scope: "col" }, t)))),
            h("tbody", null, table.columns.map((c) => columnRow(table, c, planned?.columns[c.name])))));
  }

  function columnRow(table, c, p) {
    const own = columnRule(table.name, c.name) ?? {};
    const id = `${table.name}-${c.name}`;
    const isReference = c.references.length > 0;
    const set = (key, value) => {
      // Read the rule again: another field of this row may have changed since it was drawn.
      const next = { ...columnRule(table.name, c.name) };
      if (value === undefined) delete next[key]; else next[key] = value;
      setColumn(table.name, c.name, next);
    };
    const pick = h("select", { id: `f-${id}`, "aria-label": `Generator for ${c.name}`, disabled: c.filled_by === "database" && p?.role === "omitted", onchange: (e) => {
      const rate = columnRule(table.name, c.name)?.null_probability;
      const keep = rate === undefined ? {} : { null_probability: rate };
      setColumn(table.name, c.name, e.target.value ? { ...keep, generator: e.target.value } : keep);
    } },
    h("option", { value: "" }, own.generator ? "Automatic" : automatic(p, c)),
    isReference && h("option", { value: "reference", selected: own.generator === "reference" }, "reference"),
    h("option", { value: "default", selected: own.generator === "default" }, "database default"),
    [...specs.keys()].map((name) => h("option", { value: name, selected: name === own.generator }, name)));

    let params = null;
    if (own.generator === "reference") {
      params = h("label", { class: "field" }, h("span", null, "distribution"),
        h("select", { id: `d-${id}`, onchange: (e) => set("distribution", e.target.value) },
          app.generators.distributions.map((d) => h("option", { value: d, selected: d === (own.distribution ?? "uniform") }, d))));
    } else if (own.generator && specs.has(own.generator)) {
      const spec = specs.get(own.generator);
      params = spec.params.map((key) => h("label", { class: "field" }, h("span", null, key + (spec.required.includes(key) ? " *" : "")),
        h("input", { id: `v-${id}-${key}`, value: print(own[key]), required: spec.required.includes(key), placeholder: LISTS.has(key) ? "a, b, c" : "",
          onchange: (e) => set(key, e.target.value.trim() === "" ? undefined : parse(key, e.target.value)) })));
    } else if (p?.params && Object.keys(p.params).length) {
      params = h("span", { class: "muted mono" }, Object.entries(p.params).map(([k, v]) => `${k}: ${print(v)}`).join("  "));
    }
    const rate = p?.role === "omitted" || p?.role === "identity" ? null : p?.null_probability;
    return h("tr", null,
      h("td", { class: "mono", title: c.type }, c.name, " ", keyTags(c)),
      h("td", null, pick), h("td", null, h("div", { class: "params" }, params)),
      h("td", null, c.nullable && rate !== null && h("input", { class: "pct", type: "number", min: "0", max: "100", step: "1", id: `n-${id}`,
        "aria-label": `Percentage of empty values in ${c.name}`, value: Math.round((own.null_probability ?? rate ?? 0) * 100),
        onchange: (e) => { if (e.target.checkValidity()) set("null_probability", e.target.value === "" ? undefined : Number(e.target.value) / 100); else e.target.reportValidity(); } })),
      h("td", { class: "muted" }, REASONS[p?.source] ?? p?.source));
  }

  // -- plan and preview --------------------------------------------------------
  function drawOutput() {
    const issues = plan?.issues ?? [];
    const serious = problem ? 1 : issues.filter((i) => i.severity !== "info").length;
    const tabButton = (key, text) => h("button", { type: "button", role: "tab", id: `tab-${key}`, "aria-selected": String(tab === key),
      onclick: () => { tab = key; forced = false; drawOutput(); } }, text);
    patch(tabs, h("div", { role: "tablist", "aria-label": "Result" }, tabButton("preview", "Preview"),
      tabButton("plan", serious ? `Plan (${plural(serious, "message")})` : "Plan")),
    h("span", { class: "muted" }, plan && !problem ? `${plural(plan.total_rows, "row")}, about ${size(plan.estimated_bytes)}` : ""));
    patch(panel, tab === "plan" ? planView(issues) : previewView());
  }
  function planView(issues) {
    if (problem) return h("div", { class: "issues" }, failure(problem));
    const kinds = { error: "bad", warning: "warn", info: "" };
    const order = ["error", "warning", "info"];
    return h("div", { class: "issues" },
      h("p", null, "Order: ", h("span", { class: "mono" }, plan?.order.join(" → "))),
      h("ul", { class: "stack" }, [...issues].sort((a, b) => order.indexOf(a.severity) - order.indexOf(b.severity)).map((i) =>
        h("li", null, tag(i.severity, kinds[i.severity]), h("div", null, h("code", null, i.column ? `${i.table}.${i.column}` : i.table), ` ${i.message}`,
          i.suggestion && h("div", { class: "muted" }, i.suggestion))))),
      !issues.length && h("p", { class: "muted" }, "Every constraint was understood."));
  }
  function previewView() {
    if (previewError) return h("div", { class: "issues" }, failure(previewError));
    if (previewStale && plan?.total_rows > AUTO_PREVIEW) {
      return h("div", { class: "empty" }, h("p", { class: "muted" }, `A preview generates all ${number(plan.total_rows)} rows, which can take a moment.`),
        h("button", { class: "btn", type: "button", onclick: (e) => { e.target.disabled = true; e.target.textContent = "Generating…"; loadPreview(); } }, "Load preview"));
    }
    if (!preview) return h("p", { class: "issues muted" }, "Generating…");
    const names = Object.keys(preview);
    if (!names.length) return h("p", { class: "issues muted" }, "No table is selected.");
    const name = names.includes(shownTable) ? shownTable : names.includes(current) ? current : names[0];
    const data = preview[name];
    return [h("div", { class: "tabs", role: "tablist", "aria-label": "Table in the preview" }, names.map((n) => h("button", { type: "button", role: "tab", class: "mono", "aria-selected": String(n === name), onclick: () => { shownTable = n; drawOutput(); } }, n))),
      data.rows.length ? h("table", { class: "data dense", "aria-label": `Preview of ${name}` },
        h("thead", null, h("tr", null, data.columns.map((c) => h("th", { scope: "col" }, c)))),
        h("tbody", null, data.rows.map((r) => h("tr", null, r.map((v) => (v === null ? h("td", { class: "null" }, "NULL")
          : h("td", { title: String(v) }, typeof v === "object" ? JSON.stringify(v) : String(v))))))))
        : h("p", { class: "issues muted" }, "No rows.")];
  }

  // -- dialogs -----------------------------------------------------------------
  async function configuration() {
    const view = dialog("Configuration");
    const message = h("div");
    try {
      const { yaml } = await api("config/export", { settings });
      const text = h("textarea", { id: "yaml", spellcheck: "false", "aria-label": "YAML" });
      text.value = yaml;
      swap(view.body, h("p", { class: "muted" }, "Save this as schemaviz.yaml to use the same settings on the command line and in CI. You can also paste a configuration and use it here."),
        text, message, h("div", { class: "actions" },
          h("button", { class: "btn", type: "button", async onclick() { await navigator.clipboard.writeText(text.value); swap(message, note("ok", "Copied.")); } }, "Copy"),
          h("button", { class: "btn", type: "button", onclick() { settings = fresh(); changed(); view.close(); } }, "Reset everything"),
          h("button", { class: "btn primary", type: "button", async onclick() {
            try { settings = merge((await api("config/import", { yaml: text.value })).settings); changed(); view.close(); } catch (error) { swap(message, failure(error)); }
          } }, "Use this configuration")));
    } catch (error) { swap(view.body, failure(error)); }
  }

  const summary = () => h("div", { class: "box scroll short" }, h("table", { class: "data" },
    h("thead", null, h("tr", null, h("th", { scope: "col" }, "Table"), h("th", { scope: "col", class: "num" }, "New rows"))),
    h("tbody", null, plan.order.filter((n) => !plan.tables[n].use_existing).map((n) => h("tr", null, h("td", { class: "mono" }, n), h("td", { class: "num" }, number(plan.tables[n].count)))))));
  const warnings = () => {
    const found = plan.issues.filter((i) => i.severity === "warning");
    return found.length > 0 && h("div", { class: "note warn" }, h("ul", null, found.map((i) => h("li", null, h("code", null, i.table), ` ${i.message}`))));
  };

  function exportFiles() {
    const view = dialog("Export files");
    const choice = { format: "json", folder: "schemaviz-data", overwrite: false };
    const message = h("div");
    const start = h("button", { class: "btn primary", type: "button", async onclick() {
      start.disabled = true;
      try {
        const job = await api("jobs/start", { kind: "generate", settings, ...choice });
        await follow(view, job, (done, close) => [note("ok", `Wrote ${plural(done.result.rows, "row")} to ${done.result.folder}`), reportView(done.result.report), h("div", { class: "actions" }, close)]);
      } catch (error) { swap(message, failure(error)); start.disabled = false; }
    } }, `Export ${plural(plan.total_rows, "row")}`);
    swap(view.body,
      h("div", { class: "row", role: "radiogroup", "aria-label": "Format" }, [["json", "JSON"], ["csv", "CSV"], ["sql", `SQL for ${app.state.connection.dialect}`]].map(([key, text]) =>
        h("label", { class: "check" }, h("input", { type: "radio", name: "format", checked: key === choice.format, onchange: () => { choice.format = key; } }), text))),
      field("Folder", h("input", { class: "mono", value: choice.folder, oninput: (e) => { choice.folder = e.target.value; } }), { help: `A full path, or relative to ${app.state.folder}` }),
      h("label", { class: "check" }, h("input", { type: "checkbox", onchange: (e) => { choice.overwrite = e.target.checked; } }), "Replace files from an earlier export"),
      warnings(), message, h("div", { class: "actions" }, start));
  }

  function insert() {
    const c = app.state.connection;
    const view = dialog("Insert into database");
    if (c.production_signs.length) {
      swap(view.body, note("bad", `This looks like a production database: ${c.production_signs.join("; ")}.`),
        h("p", null, "SchemaViz never writes to it. Connect to a development or test database, or export SQL files."),
        h("div", { class: "actions" }, h("button", { class: "btn", type: "button", onclick: view.close }, "Close")));
      return;
    }
    const message = h("div");
    let typed = "", hostOk = !c.remote_host;
    const start = h("button", { class: "btn primary", type: "button", disabled: true, async onclick() {
      start.disabled = true;
      try {
        const job = await api("jobs/start", { kind: "apply", settings, confirm: typed, allow_host: hostOk ? c.remote_host : null });
        await follow(view, job, (done, close) => [note("ok", `Inserted ${plural(done.result.rows, "row")} into ${c.database}. Existing rows were not changed.`),
          h("div", { class: "actions" }, h("button", { class: "btn primary", type: "button", onclick: () => { view.close(); verifyDialog(); } }, "Verify constraints"), close)]);
      } catch (error) { swap(message, failure(error)); check(); }
    } }, `Insert ${plural(plan.total_rows, "row")}`);
    const check = () => { start.disabled = typed !== c.database || !hostOk; };
    swap(view.body,
      h("dl", { class: "facts" }, h("dt", null, "Server"), h("dd", null, `${c.dialect}, ${c.host ?? "local file"}`), h("dt", null, "Database"), h("dd", null, h("strong", null, c.database)),
        c.schema && [h("dt", null, "Schema"), h("dd", null, c.schema)]),
      summary(), warnings(),
      h("p", { class: "muted" }, "Everything happens in one transaction. If anything fails, nothing is kept."),
      c.remote_host && h("label", { class: "check" }, h("input", { type: "checkbox", onchange: (e) => { hostOk = e.target.checked; check(); } }), `${c.remote_host} is a development or test server`),
      field(`Type ${c.database} to confirm`, h("input", { id: "confirm", class: "mono", autocomplete: "off", spellcheck: "false", oninput: (e) => { typed = e.target.value; check(); },
        onkeydown: (e) => { if (e.key === "Enter" && !start.disabled) start.click(); } })),
      message, h("div", { class: "actions" }, start));
    document.getElementById("confirm").focus();
  }

  swap(root, h("div", { class: "fill" }, bar, h("div", { class: "ws" },
    h("section", { class: "tables", "aria-label": "Tables" }, tableTools, list), cols,
    h("section", { class: "out", "aria-label": "Plan and preview" }, tabs, panel))));
  drawBar(); drawTables(); drawColumns(); drawOutput();
  update();
  return () => { alive = false; clearTimeout(timer); };
}
