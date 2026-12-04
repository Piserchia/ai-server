// Small DOM helpers. Everything the app shows goes through `el`, which only
// ever creates elements and TEXT nodes: text from the ledger (card titles,
// chat, commit subjects) is never parsed as markup.

const BOOLEAN_ATTRS = new Set(["disabled", "hidden", "open", "required", "readonly"]);

export function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (BOOLEAN_ATTRS.has(key)) node[key] = Boolean(value);
    else node.setAttribute(key, String(value));
  }
  append(node, children);
  return node;
}

export function append(node, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false || child === "") continue;
    node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

export function replace(node, ...children) {
  return append(clear(node), children);
}

function detach(node) {
  if (node.parentNode) node.parentNode.removeChild(node);
}

// True while the person is typing inside `node`: a re-render would lose it.
export function isEditing(node) {
  const active = document.activeElement;
  return Boolean(active && node.contains(active)
    && (active.tagName === "TEXTAREA" || active.tagName === "INPUT"));
}

const WORDS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight",
  "Nine", "Ten", "Eleven", "Twelve"];

export function spell(n) {
  return n >= 0 && n < WORDS.length ? WORDS[n] : String(n);
}

export function plural(n, one, many) {
  return n === 1 ? one : (many || `${one}s`);
}

export function money(value) {
  if (value === null || value === undefined) return null;
  const n = Number(value);
  return n >= 10 || Number.isInteger(n) ? `$${Math.round(n)}` : `$${n.toFixed(2)}`;
}

export function clock(iso) {
  if (!iso) return "";
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return "";
  const time = when.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const today = new Date();
  if (when.toDateString() === today.toDateString()) return time;
  const day = when.toLocaleDateString([], { month: "short", day: "numeric" });
  return `${day}, ${time}`;
}

// Only http(s) links from the ledger become clickable.
export function safeUrl(value) {
  return typeof value === "string" && /^https?:\/\/\S+$/i.test(value) ? value : null;
}

export function toast(message, kind) {
  const host = document.getElementById("toasts");
  if (!host) return;
  const node = el("div", { class: `toast${kind === "bad" ? " toast-bad" : ""}` }, message);
  host.appendChild(node);
  window.setTimeout(() => detach(node), kind === "bad" ? 7000 : 3500);
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("Copied");
  } catch (cause) {
    const area = el("textarea", { class: "offscreen", readonly: true });
    area.value = text;
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    detach(area);
    toast(ok ? "Copied" : "Could not copy. Select the text and copy it by hand.",
      ok ? "" : "bad");
  }
}

// Run an action from a button: disable it while it runs, say what happened.
export async function act(button, work, done) {
  if (button.disabled) return;
  button.disabled = true;
  try {
    // `done` is the words to show, or a function that makes them from what
    // `work` returned (so a toast can tell the truth about what happened).
    const out = await work();
    const said = typeof done === "function" ? done(out) : done;
    if (said) toast(said);
  } catch (err) {
    toast(err.message, "bad");
  } finally {
    button.disabled = false;
  }
}

// Remember what a section last showed, so an unchanged poll redraws nothing.
export function memo() {
  const seen = new Map();
  return (key, data) => {
    const text = JSON.stringify(data);
    if (seen.get(key) === text) return false;
    seen.set(key, text);
    return true;
  };
}
