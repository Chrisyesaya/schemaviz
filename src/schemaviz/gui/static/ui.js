// Small helpers. Text always becomes a text node, so data from a database cannot inject markup.

const SVG = "http://www.w3.org/2000/svg";

function handle(event) { this.handlers[event.type]?.call(this, event); }

function build(node, props, children) {
  for (const [key, value] of Object.entries(props ?? {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) {
      (node.handlers ??= {})[key.slice(2)] = value;
      node.addEventListener(key.slice(2), handle);
    }
    else if (key === "value" || key === "checked" || key === "disabled") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child !== undefined && child !== null && child !== false) node.append(child);
  }
  if (node instanceof HTMLInputElement) node.rendered = node.value;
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

/**
 * Change the content of a node to match new children, but keep the elements that stay. A field
 * therefore keeps its cursor, selection and unfinished text while a new plan arrives. Do not hold on
 * to elements passed in here: an existing one may be shown in their place.
 */
export function patch(node, ...children) {
  const wanted = children.flat(Infinity).filter(Boolean)
    .map((child) => (child instanceof Node ? child : document.createTextNode(child)));
  wanted.forEach((next, i) => {
    const now = node.childNodes[i];
    if (!now) node.append(next); else morph(now, next);
  });
  while (node.childNodes.length > wanted.length) node.lastChild.remove();
}

function morph(now, next) {
  if (now.nodeType !== next.nodeType || now.nodeName !== next.nodeName || now.id !== next.id) {
    now.replaceWith(next);
    return;
  }
  if (now.nodeType === Node.TEXT_NODE) {
    if (now.data !== next.data) now.data = next.data;
    return;
  }
  for (const { name } of [...now.attributes]) if (!next.hasAttribute(name)) now.removeAttribute(name);
  for (const { name, value } of next.attributes) if (now.getAttribute(name) !== value) now.setAttribute(name, value);
  for (const type of Object.keys(next.handlers ?? {})) if (!now.handlers?.[type]) now.addEventListener(type, handle);
  now.handlers = next.handlers;
  patch(now, [...next.childNodes]);
  if ("disabled" in next) now.disabled = next.disabled;
  if (now instanceof HTMLInputElement) {
    const typing = now === document.activeElement && now.value !== now.rendered;
    now.checked = next.checked;
    if (!typing && now.value !== next.value) now.value = next.value;
    now.rendered = next.rendered;
  } else if (now instanceof HTMLSelectElement) now.value = next.value;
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
