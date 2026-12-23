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
    else if (key.startsWith("--")) node.style.setProperty(key, value); // the CSP forbids style attributes in markup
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

const ICONS = {
  overview: "M4 5h7v6H4zM13 5h7v3h-7zM13 11h7v8h-7zM4 14h7v5H4z",
  connections: "M5 7c0-3.300 14-3.300 14 0v10c0 3.300-14 3.300-14 0zM5 7c0 3.300 14 3.300 14 0M5 12c0 3.300 14 3.300 14 0",
  schema: "M4 5h16v14H4zM4 10h16M10 10v9",
  diagram: "M3 5h7v5H3zM14 14h7v5h-7zM6.500 10v6.500H14",
  generate: "M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.500 2.500M15.500 15.500 18 18M18 6l-2.500 2.500M8.500 15.500 6 18",
  runs: "M12 4a8 8 0 1 0 .01 0M12 8v4.500l3 2",
  search: "M10.500 4.500a6 6 0 1 0 .01 0M15 15l5 5", close: "M6 6l12 12M18 6 6 18", plus: "M12 5v14M5 12h14", minus: "M5 12h14",
  dice: "M4 4h16v16H4zM8.500 8.500h.01M15.500 8.500h.01M12 12h.01M8.500 15.500h.01M15.500 15.500h.01", down: "M7 10l5 5 5-5",
  fit: "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5", moon: "M19 14.500A8 8 0 0 1 9.500 5a7.500 7.500 0 1 0 9.500 9.500z",
  sun: "M12 8a4 4 0 1 0 .01 0M12 2.500v2M12 19.500v2M2.500 12h2M19.500 12h2M5.300 5.300l1.400 1.400M17.300 17.300l1.400 1.400M18.700 5.300l-1.400 1.400M6.700 17.300l-1.400 1.400",
};
export const icon = (name) => s("svg", { class: "icon", viewBox: "0 0 24 24", "aria-hidden": "true" }, s("path", { d: ICONS[name] }));

/** Offer a file for download. */
export function save(name, content, type) {
  const link = h("a", { href: URL.createObjectURL(new Blob([content], { type })), download: name });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10_000);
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
