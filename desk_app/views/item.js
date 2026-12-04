// The item drawer: one card in full, over the Project screen.

import { get, post } from "../api.js";
import { act, clear, el, memo, money, replace } from "../ui.js";
import { stepNodes } from "./cards.js";

const KIND_WORDS = {
  request: "Request", workstream: "Work in flight", owner_action: "Needs you",
  proposal: "Suggestion",
};
const STATUS_WORDS = {
  open: "Open", planned: "Planned", working: "Working", verifying: "Being checked",
  delivered: "Delivered", closed: "Closed", blocked: "Blocked",
  needs_owner: "Waiting on you", cancelled: "Cancelled", done: "Done",
  dismissed: "Dismissed", approved: "Approved",
};

const ORDER_WORDS = {
  queued: "Waiting to start", running: "Being built", evaluating: "Being checked",
  passed: "Passed", failed: "Failed", cancelled: "Cancelled",
};
const ROLE_WORDS = { worker: "Build", evaluator: "Check" };
const LANE_WORDS = { claude: "Claude", gpt: "GPT", grok: "Grok" };

// One work order: what it is, where it stands, and each session it has had.
function orderRow(order) {
  let state = ORDER_WORDS[order.status] || order.status;
  if (order.round > 1 && (order.status === "running" || order.status === "evaluating")) {
    state += `, round ${order.round}`;
  }
  const notes = [];
  if (order.held) notes.push(`Not started: ${order.held}.`);
  if (order.failed_reason) notes.push(`Why it failed: ${order.failed_reason}.`);
  const cost = money(order.cost_usd_list);
  const jobs = order.jobs.map((job) => {
    const jobCost = money(job.cost_usd_list);
    return el("li", { class: "line" },
      el("a", { class: "line-main", href: `#/job/${job.id}` },
        `${ROLE_WORDS[job.role] || job.role}${job.round > 1 ? `, round ${job.round}` : ""}`),
      el("span", { class: `tag tag-${job.status}` }, job.status),
      el("span", { class: "fine" },
        [job.age ? `${job.age} ago` : null, jobCost ? `${jobCost} list-equivalent` : null]
          .filter(Boolean).join(", ")));
  });
  const findings = order.status !== "passed" && order.last_findings.length
    ? el("div", { class: "field" },
      el("div", { class: "field-label" }, "What the check found"),
      el("ul", { class: "criteria" }, order.last_findings.map((f) => el("li", {}, f))))
    : null;
  const commits = order.commits.length ? el("p", { class: "fine" },
    `${order.commits.length === 1 ? "Commit" : "Commits"} `
    + order.commits.map((c) => c.sha).join(", ")) : null;
  return el("li", { class: `order order-${order.status}` },
    el("div", { class: "order-head" },
      el("span", { class: "order-number" }, `Order ${order.sequence}`),
      el("span", { class: "order-title" }, order.title),
      el("span", { class: `tag tag-order-${order.status}` }, state),
      el("span", { class: "tag tag-lane" }, LANE_WORDS[order.lane] || order.lane)),
    notes.length ? el("p", { class: "card-note" }, notes.join(" ")) : null,
    findings,
    jobs.length ? el("ul", { class: "order-jobs" }, jobs) : null,
    commits,
    cost ? el("p", { class: "fine" }, `This order has cost ${cost}, list-equivalent.`) : null);
}

function ordersPart(data) {
  if (!Array.isArray(data.orders) || !data.orders.length) return null;
  const spend = data.spend;
  return el("section", { class: "drawer-part" },
    el("h3", { class: "column-title" }, "Work orders"),
    el("ol", { class: "orders" }, data.orders.map(orderRow)),
    spend ? el("p", { class: "fine" },
      `Building this has cost ${money(spend.usd_list)} of a ${money(spend.limit_usd)} `
      + "limit so far, list-equivalent. Past the limit it stops and asks you.") : null);
}

function sourceWords(ref) {
  return ref.startsWith("message:") ? "your message in the chat" : ref;
}

function list(kind, title, entries) {
  if (!Array.isArray(entries) || !entries.length) return null;
  return el("section", { class: "drawer-part" },
    el("h3", { class: "column-title" }, title),
    el(kind, { class: kind === "ol" ? "steps plain" : "criteria" },
      entries.map((entry) => el("li", {}, entry))));
}

export function openItem(itemId, ctx) {
  const host = document.getElementById("drawer");
  const previousFocus = document.activeElement;
  const changed = memo();
  let closed = false;

  const body = el("div", { class: "drawer-body" }, el("p", { class: "empty" }, "Loading…"));
  const closeButton = el("button", { class: "btn btn-quiet", type: "button",
    onClick: () => close(false) }, "Close");
  const panel = el("aside", { class: "drawer-panel", role: "dialog", "aria-modal": "true",
    "aria-label": "Card" }, el("div", { class: "drawer-bar" }, closeButton), body);
  const scrim = el("div", { class: "drawer-scrim", onClick: () => close(false) });
  replace(host, scrim, panel);
  closeButton.focus();

  function onKey(event) {
    if (event.key === "Escape") close(false);
  }
  document.addEventListener("keydown", onKey);

  function close(silent) {
    if (closed) return;
    closed = true;
    document.removeEventListener("keydown", onKey);
    clear(host);
    if (previousFocus && document.contains(previousFocus)) previousFocus.focus();
    if (!silent) ctx.onClose();
  }

  function action(label, payload, done, style) {
    const button = el("button", { class: `btn ${style || "btn-quiet"}`, type: "button" }, label);
    button.addEventListener("click", () => act(button, async () => {
      await post(`/api/desk/items/${itemId}/actions`, payload);
      ctx.refreshNow();
    }, done));
    return button;
  }

  function draw(data) {
    const card = data.card;
    const actions = [];
    if (card.open && (card.kind === "request" || card.kind === "workstream")) {
      actions.push(action("Ask where this stands", { action: "nudge" },
        "Asked. The answer will appear in the chat.", "btn-ink"));
    }
    if (card.open && card.kind === "request") {
      const running = (data.orders || []).some((o) =>
        ["queued", "running", "evaluating"].includes(o.status));
      actions.push(action(running ? "Cancel this request and its work orders"
        : "Cancel this request", { action: "cancel" }, "Cancelled"));
    }
    if (!card.open && (card.kind === "request" || card.kind === "owner_action")) {
      actions.push(action("Reopen", { action: "reopen" }, "Reopened", "btn-ink"));
    }
    replace(body,
      el("p", { class: "fine" },
        `${KIND_WORDS[card.kind] || card.kind} on ${data.desk.label}, `
        + `${(STATUS_WORDS[card.status] || card.status).toLowerCase()}`),
      el("h2", { class: "drawer-title" }, card.title),
      card.check_note ? el("p", { class: "check-note" }, card.check_note) : null,
      card.blocked_reason ? el("p", { class: "card-note" }, card.blocked_reason) : null,
      card.body ? el("section", { class: "drawer-part" },
        el("h3", { class: "column-title" },
          card.source === "owner" ? "What you asked" : "Details"),
        el("p", { class: "owner-words" }, card.body)) : null,
      list("ol", "Plan", card.plan),
      list("ul", "Done when", card.acceptance),
      ordersPart(data),
      card.why ? el("section", { class: "drawer-part" },
        el("h3", { class: "column-title" }, "Why it matters"),
        el("p", {}, card.why)) : null,
      Array.isArray(card.steps) && card.steps.length ? el("section", { class: "drawer-part" },
        el("h3", { class: "column-title" }, "Steps"),
        el("ol", { class: "steps" },
          card.steps.map((step) => el("li", {}, stepNodes(step))))) : null,
      card.answer ? el("section", { class: "drawer-part" },
        el("h3", { class: "column-title" }, "Your answer"),
        el("p", { class: "owner-words" }, card.answer)) : null,
      data.waiting_on.length ? el("section", { class: "drawer-part" },
        el("h3", { class: "column-title" }, "Waiting on you for"),
        el("ul", { class: "criteria" },
          data.waiting_on.map((w) => el("li", {}, w.title)))) : null,
      el("p", { class: "fine" },
        `Checked ${card.as_of_age} ago`,
        card.source_ref ? `. Source: ${sourceWords(card.source_ref)}` : ""),
      actions.length ? el("div", { class: "row-actions" }, actions) : null);
  }

  async function refresh() {
    if (closed) return;
    try {
      const data = await get(`/api/desk/items/${itemId}`);
      if (!closed && changed("item", data)) draw(data);
    } catch (err) {
      if (!closed) replace(body, el("p", { class: "empty" }, err.message));
    }
  }

  refresh();
  return { refresh, close };
}
