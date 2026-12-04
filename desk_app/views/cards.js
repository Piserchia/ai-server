// Cards shared by the Home and Project screens: the "Needs you" slips, the
// board cards and the delivery cards.

import { post } from "../api.js";
import { act, copyText, el, safeUrl } from "../ui.js";

const SOURCE_WORDS = {
  request: "From your request",
  loop: "From a scheduled loop",
  session: "From a terminal session",
};

function labelled(label, text) {
  if (!text) return null;
  return el("div", { class: "field" },
    el("div", { class: "field-label" }, label),
    el("p", { class: "field-text" }, text));
}

async function itemAction(ctx, id, body) {
  await post(`/api/desk/items/${id}/actions`, body);
  // The card is about to change or leave. Let go of any box inside it first:
  // a section is not redrawn while the person is typing in it.
  if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
  ctx.refreshNow();
}

// ── Needs you ──────────────────────────────────────────────────────────────

// A step is plain text. Anything between backticks is something to copy — a
// command, a line to paste — and gets its own Copy button; the rest does not.
export function stepNodes(step) {
  const parts = String(step).split("`");
  if (parts.length < 3 || parts.length % 2 === 0) {
    return [el("span", { class: "step-text" }, String(step))];
  }
  return parts.map((part, index) => {
    if (index % 2 === 0) return part ? el("span", { class: "step-text" }, part) : null;
    return el("span", { class: "copyable" },
      el("code", {}, part),
      el("button", { class: "btn btn-quiet btn-small", type: "button",
        onClick: () => copyText(part) }, "Copy"));
  });
}

function slipDetail(card, state, ctx) {
  const hasSteps = Array.isArray(card.steps) && card.steps.length > 0;
  const steps = hasSteps ? el("ol", { class: "steps" },
    card.steps.map((step) => el("li", {}, stepNodes(step)))) : null;

  let answer = null;
  if (card.question) {
    const box = el("textarea", { class: "answer-box", rows: "3",
      "aria-label": `Your answer to: ${card.question}`,
      onInput: () => state.drafts.set(card.id, box.value) });
    box.value = state.drafts.get(card.id) || "";
    const send = el("button", { class: "btn btn-ink", type: "button" }, "Send answer");
    send.addEventListener("click", () => act(send, async () => {
      await itemAction(ctx, card.id, { action: "answer", answer: box.value });
      state.drafts.delete(card.id);
      state.expanded.delete(card.id);
    }, "Answer sent"));
    answer = el("div", { class: "field" },
      el("div", { class: "field-label" }, "The question"),
      el("p", { class: "field-text question" }, card.question),
      box, el("div", { class: "row-actions" }, send));
  }

  const done = el("button", { class: "btn btn-ink", type: "button" }, "Done");
  done.addEventListener("click", () => act(done, async () => {
    await itemAction(ctx, card.id, { action: "done" });
    state.expanded.delete(card.id);
  }, "Marked done"));
  const snooze = el("button", { class: "btn btn-quiet", type: "button" }, "Snooze 3 days");
  snooze.addEventListener("click", () => act(snooze,
    () => itemAction(ctx, card.id, { action: "snooze", days: 3 }), "Snoozed for 3 days"));
  const dismiss = el("button", { class: "btn btn-quiet", type: "button" }, "Dismiss");
  dismiss.addEventListener("click", () => act(dismiss,
    () => itemAction(ctx, card.id, { action: "dismiss" }), "Dismissed"));

  return el("div", { class: "slip-detail" },
    labelled("Why it matters", card.why),
    labelled("What it unblocks", card.unblocks),
    steps ? el("div", { class: "field" },
      el("div", { class: "field-label" }, "Steps"), steps) : null,
    answer,
    card.source_ref ? el("p", { class: "fine" }, `Source: ${card.source_ref}`) : null,
    el("div", { class: "row-actions" }, hasSteps || !card.question ? done : null,
      snooze, dismiss));
}

function slip(card, state, ctx, showDesk) {
  const open = state.expanded.has(card.id);
  const isQuestion = Boolean(card.question) && !(card.steps && card.steps.length);
  const toggle = () => {
    if (open) state.expanded.delete(card.id);
    else state.expanded.add(card.id);
    ctx.redraw();
  };
  return el("li", { class: `slip${card.severity === "high" ? " slip-high" : ""}` },
    el("div", { class: "slip-head" },
      el("button", { class: "slip-toggle", type: "button", "aria-expanded": String(open),
        onClick: toggle },
        showDesk ? el("span", { class: "slip-desk" }, card.desk_label) : null,
        el("span", { class: "slip-title" }, card.title),
        card.severity === "high" ? el("span", { class: "tag tag-high" }, "High") : null,
        card.effort ? el("span", { class: "slip-effort" }, card.effort) : null),
      el("button", { class: "btn btn-ink slip-open", type: "button", onClick: toggle },
        open ? "Close" : (isQuestion ? "Answer" : "Open steps"))),
    open ? slipDetail(card, state, ctx) : null);
}

export function needsYouList(cards, state, ctx, showDesk) {
  return el("ul", { class: "slips" }, cards.map((c) => slip(c, state, ctx, showDesk)));
}

// ── Board ──────────────────────────────────────────────────────────────────

const BLOCKED_WORDS = {
  owner: "you", worker: "a worker", evaluation: "the check", access: "access",
  capability: "something that has to be built first", quota: "the Claude limit",
  external: "something outside the server",
};

function statusWords(card) {
  if (card.status === "needs_owner") return "Waiting on you";
  if (card.status === "blocked") {
    return `Blocked on ${BLOCKED_WORDS[card.blocked_on] || "something"}`;
  }
  if (card.status === "open" && card.kind === "request") return "Not planned yet";
  if (card.status === "planned") return "Planned";
  if (card.status === "verifying") return "Being checked";
  return null;
}

export function workCard(card, onOpen) {
  const words = statusWords(card);
  return el("li", {},
    el("button", { class: `card card-${card.column}`, type: "button",
      onClick: () => onOpen(card.id) },
      el("span", { class: "card-title" }, card.title),
      words ? el("span", { class: "card-status" }, words) : null,
      card.blocked_reason ? el("span", { class: "card-note" }, card.blocked_reason) : null,
      card.kind === "request" && card.check_note
        ? el("span", { class: "card-note" }, card.check_note) : null,
      el("span", { class: "fine" },
        `${card.kind === "request" ? "You asked" : "In flight"}, checked ${card.as_of_age} ago`)));
}

export function deliveryCard(delivery) {
  const evidence = delivery.evidence || {};
  const commits = Array.isArray(evidence.commits) ? evidence.commits : [];
  const checks = Array.isArray(evidence.checks) ? evidence.checks : [];
  const url = safeUrl(evidence.url);
  const unknownWhy = delivery.why_source === "not recorded";
  return el("li", {},
    el("article", { class: "card card-delivered" },
      el("h4", { class: "card-title" }, delivery.what),
      el("p", { class: `card-why${unknownWhy ? " card-why-unknown" : ""}` },
        unknownWhy ? "Why it matters was not recorded." : delivery.why),
      unknownWhy ? null : el("p", { class: "fine" }, `Why, according to ${delivery.why_source}`),
      commits.length ? el("p", { class: "fine" },
        `${commits.length === 1 ? "Commit" : "Commits"} ${commits.map((c) => String(c).slice(0, 10)).join(", ")}`) : null,
      checks.length ? el("ul", { class: "checks" }, checks.map((c) => el("li", {}, c))) : null,
      el("p", { class: "fine" },
        `${SOURCE_WORDS[delivery.source] || "Shipped"}, ${delivery.age} ago`,
        url ? [". ", el("a", { href: url, target: "_blank", rel: "noopener noreferrer" },
          "Open it")] : null)));
}
