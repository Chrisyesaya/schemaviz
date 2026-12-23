// Small helpers. Text always becomes a text node, so data from a database cannot inject markup.

const SVG = "http://www.w3.org/2000/svg";

function build(node, props, children) {
  for (const [key, value] of Object.entries(props ?? {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "value" || key === "checked" || key === "disabled") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child !== undefined && child !== null && child !== false) node.append(child);
  }
  return node;
}

export const h = (tag, props, ...children) => build(document.createElement(tag), props, children);
export const s = (tag, props, ...children) => build(document.createElementNS(SVG, tag), props, children);

/** Replace the content of a node and keep focus and scroll position where they were. */
export function swap(node, ...children) {
  const active = node.contains(document.activeElement) ? document.activeElement.id : "";
  const { scrollTop, scrollLeft } = node;
  node.replaceChildren(...children.flat(Infinity).filter(Boolean));
  node.scrollTop = scrollTop;
  node.scrollLeft = scrollLeft;
  if (active) document.getElementById(active)?.focus({ preventScroll: true });
}

export const number = (value) => Number(value ?? 0).toLocaleString("en-US");
export const plural = (n, one, many = `${one}s`) => `${number(n)} ${n === 1 ? one : many}`;
export const tag = (text, kind = "") => h("span", { class: `tag ${kind}` }, text);

export function size(bytes) {
  return bytes > 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`;
}

export function ago(iso) {
  const minutes = Math.round((Date.now() - new Date(iso)) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 1440) return `${Math.round(minutes / 60)} h ago`;
  return new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export function note(kind, message, suggestion) {
  return h("div", { class: `note ${kind}`, role: kind === "bad" ? "alert" : "status" },
    h("pre", null, message), suggestion && h("p", null, suggestion));
}
export const failure = (error) => note("bad", error.message, error.suggestion);

export function field(label, control, options = {}) {
  return h("label", { class: `field ${options.class ?? ""}` }, h("span", null, label), control,
    options.help && h("small", null, options.help));
}

/** Show a modal dialog. Returns the body, a close function and the element. */
export function dialog(title, onclose) {
  const body = h("div", { class: "body" });
  const element = h("dialog", { "aria-label": title },
    h("div", { class: "head" }, h("h2", null, title),
      h("button", { class: "btn quiet small", type: "button", onclick: () => element.close() }, "Close")),
    body);
  element.addEventListener("close", () => { element.remove(); onclose?.(); });
  document.body.append(element);
  element.showModal();
  return { body, element, close: () => element.close() };
}

// -- server --------------------------------------------------------------------

const match = location.hash.match(/token=([\w-]+)/);
if (match) {
  sessionStorage.setItem("sv:token", match[1]);
  history.replaceState(null, "", location.pathname + "#/");
}

export async function api(path, body = {}) {
  let response;
  try {
    response = await fetch(`/api/${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-SchemaViz-Token": sessionStorage.getItem("sv:token") ?? "" },
      body: JSON.stringify(body),
    });
  } catch {
    throw { message: "SchemaViz is not running any more.", suggestion: "Start it again with: schemaviz ui" };
  }
  const data = await response.json();
  if (!response.ok) throw data.error;
  return data;
}
