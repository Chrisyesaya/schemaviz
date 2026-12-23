import { api, failure, field, h, note, swap } from "./ui.js";
import { app, drawShell, go, refresh } from "./app.js";

const TYPES = [["sqlite", "SQLite", ""], ["postgresql", "PostgreSQL", "5432"], ["mysql", "MySQL", "3306"],
  ["mariadb", "MariaDB", "3306"], ["mssql", "SQL Server", "1433"]];
const label = (dialect) => TYPES.find(([key]) => key === dialect)?.[1] ?? dialect;

export function connections(root, [selected]) {
  const { profiles, connection } = app.state;
  const saved = profiles.find((p) => p.id === selected);
  const current = saved ?? (selected === "new" || !profiles.length ? null
    : profiles.find((p) => p.id === connection?.profile) ?? profiles[0]);
  swap(root, h("div", { class: "split" },
    h("div", { class: "side" },
      h("div", { class: "tools" }, h("a", { class: "btn", href: "#/connections/new" }, "Add a connection")),
      h("div", { class: "list" },
        profiles.length ? profiles.map((p) => h("button", { class: "item", type: "button",
          "aria-current": p === current ? "true" : null, onclick: () => go(`connections/${p.id}`) },
        h("span", null, p.name), h("small", null, connection?.profile === p.id ? "connected" : p.url_env ? "variable" : label(p.dialect))))
          : h("p", { class: "muted note" }, "Saved connections appear here."))),
    h("div", { class: "detail" }, form(current))));
}

function form(profile) {
  const draft = { dialect: "postgresql", ...profile };
  const isOpen = profile && app.state.connection?.profile === profile.id;
  const output = h("div", { class: "stack" });
  const fields = h("div", { class: "form" });
  let schemas = [];

  const input = (key, props = {}) => h("input", { id: `c-${key}`, value: draft[key] ?? "", autocomplete: "off", spellcheck: "false",
    oninput: (e) => { draft[key] = e.target.value; }, ...props });

  function drawFields() {
    const variable = draft.mode ? draft.mode === "variable" : Boolean(draft.url_env);
    const sqlite = draft.dialect === "sqlite";
    swap(fields,
      field("Name", input("name", { placeholder: "Shop, development" })),
      h("div", { class: "row", role: "radiogroup", "aria-label": "How to connect" },
        [["details", "Enter details"], ["variable", "Read an environment variable"]].map(([mode, text]) =>
          h("label", { class: "check" }, h("input", { type: "radio", name: "mode", id: `c-${mode}`, checked: variable === (mode === "variable"),
            onchange: () => { draft.mode = mode; drawFields(); } }), text))),
      variable
        ? field("Variable", input("url_env", { placeholder: "DATABASE_URL", class: "mono" }), {
          help: "It holds the full URL. Set it before you start SchemaViz." })
        : [field("Database type", h("select", { id: "c-dialect", onchange: (e) => { draft.dialect = e.target.value; drawFields(); } },
          TYPES.map(([key, text]) => h("option", { value: key, selected: key === draft.dialect }, text)))),
        sqlite
          ? field("File", input("database", { placeholder: "C:\\projects\\shop\\dev.db", class: "mono" }), {
            help: `A full path, or relative to ${app.state.folder}` })
          : [field("Host", input("host", { placeholder: "localhost" }), { class: "s4" }),
            field("Port", input("port", { placeholder: TYPES.find(([k]) => k === draft.dialect)[2], inputmode: "numeric" }), { class: "s2" }),
            field("Database", input("database", { placeholder: "shop_dev" })),
            field("User", input("username"), { class: "s3" }),
            field("Password", input("password", { type: "password", autocomplete: "new-password" }), {
              class: "s3", help: "Kept in memory until you stop SchemaViz. Never saved." })]],
      !(sqlite && !variable) && field("Schema", input("schema", { placeholder: "Default", list: "c-schemas" }), {
        help: "Test the connection to get suggestions." }),
      h("datalist", { id: "c-schemas" }, schemas.map((name) => h("option", { value: name }))));
  }

  const payload = () => {
    const variable = draft.mode ? draft.mode === "variable" : Boolean(draft.url_env);
    return { ...draft, url_env: variable ? draft.url_env || "DATABASE_URL" : "" };
  };

  const act = (text, kind, work) => {
    const button = h("button", { class: `btn ${kind}`, type: "button", async onclick() {
      button.disabled = true;
      swap(output, h("p", { class: "muted", role: "status" }, "Working…"));
      try { await work(); } catch (error) { swap(output, failure(error)); }
      button.disabled = false;
    } }, text);
    return button;
  };

  async function save() {
    const stored = await api("connections/save", payload());
    draft.id = stored.id;
    await refresh();
    return stored;
  }

  drawFields();
  return h("div", { class: "stack" },
    h("h1", null, profile ? profile.name : "Add a connection"),
    fields,
    h("div", { class: "row" },
      act(isOpen ? "Save and reconnect" : "Save and connect", "primary", async () => {
        const stored = await save();
        await api("connect", { id: stored.id, password: draft.password });
        app.schema = null;
        await refresh();
        drawShell();
        go("");
      }),
      act("Test connection", "", async () => {
        const result = await api("connections/test", payload());
        schemas = result.schemas;
        drawFields();
        swap(output, note("ok", `Connected to ${result.description} (server ${result.version}).`),
          result.production_signs.length > 0 && note("warn", `SchemaViz will not write to this database: ${result.production_signs.join("; ")}.`));
      }),
      act("Save", "", async () => { const stored = await save(); go(`connections/${stored.id}`); swap(output, note("ok", "Saved.")); }),
      isOpen && act("Disconnect", "", async () => { await api("disconnect"); await refresh(); drawShell(); go("connections/new"); go(`connections/${profile.id}`); }),
      profile && act("Delete", "quiet danger", async () => {
        if (!confirm(`Delete the saved connection "${profile.name}"? The database is not touched.`)) { swap(output); return; }
        await api("connections/delete", { id: profile.id });
        await refresh();
        drawShell();
        go("connections/new");
      })),
    output);
}
