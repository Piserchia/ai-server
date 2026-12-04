// Project: the manager, what needs you here, the board (working / blocked /
// delivered), the raw activity underneath, and the chat with the manager.

import { get, post } from "../api.js";
import { act, clock, el, isEditing, memo, money, plural, replace } from "../ui.js";
import { deliveryCard, needsYouList, suggestionList, workCard } from "./cards.js";
import { openItem } from "./item.js";

function column(title, empty, cards) {
  return el("section", { class: "column" },
    el("h3", { class: "column-title" }, `${title} `,
      el("span", { class: "count" }, String(cards.length))),
    cards.length ? el("ul", { class: "cards" }, cards)
      : el("p", { class: "empty" }, empty));
}

export function mount(root, params, ctx) {
  const desk = params.desk;
  const state = { expanded: new Set(), drafts: new Map(), confirming: false, sending: false };
  const changed = memo();
  let last = null;
  let drawer = null;
  let openId = null;

  const head = el("header", { class: "project-head" });
  const needs = el("section", { class: "project-needs" });
  const suggests = el("section", { class: "suggest-tray", "aria-label": "Suggestions" });
  suggests.hidden = true;
  const board = el("section", { class: "board", "aria-label": "Board" });
  const activity = el("section", { class: "activity", "aria-label": "Activity" });
  const messages = el("ol", { class: "msgs" });
  const busy = el("p", { class: "busy", hidden: true });
  const box = el("textarea", { class: "composer-box", rows: "2", "aria-label": "Message" });
  const send = el("button", { class: "btn btn-ink", type: "submit" }, "Send");
  const form = el("form", { class: "composer" }, box, send);
  const chatTitle = el("h2", { class: "chat-title" }, "Chat");
  const chat = el("aside", { class: "chat", "aria-labelledby": "chat-title" },
    chatTitle, messages, busy, form);
  chatTitle.id = "chat-title";

  replace(root,
    el("div", { class: "project" },
      el("div", { class: "project-main" }, head, needs, suggests, board, activity),
      chat));

  const cardCtx = { refreshNow: ctx.refreshNow, redraw: () => drawNeeds(true) };
  const suggestCtx = { refreshNow: ctx.refreshNow, redraw: () => drawSuggests(true) };
  const boardCtx = { refreshNow: ctx.refreshNow, redraw: () => drawBoard(true) };
  const showItem = (id) => ctx.navigate(`#/p/${desk}/i/${id}`);

  // ── header ────────────────────────────────────────────────────────────────

  function briefControl(pm) {
    if (!pm || pm.status !== "active") return null;
    const label = pm.briefed ? `Have ${pm.name} read it again` : `Brief ${pm.name}`;
    if (!state.confirming) {
      return el("button", { class: `btn btn-small ${pm.briefed ? "btn-quiet" : "btn-ink"}`,
        type: "button", onClick: () => { state.confirming = true; drawHead(true); } }, label);
    }
    const start = el("button", { class: "btn btn-ink btn-small", type: "button" }, "Start");
    start.addEventListener("click", () => act(start, async () => {
      await post(`/api/desk/projects/${desk}/manager/intake`);
      state.confirming = false;
      ctx.refreshNow();
    }, `${pm.name} is reading the project`));
    return el("span", { class: "confirm" },
      el("span", { class: "fine" },
        `${pm.name} reads the whole project once. That is one long session.`),
      start,
      el("button", { class: "btn btn-quiet btn-small", type: "button",
        onClick: () => { state.confirming = false; drawHead(true); } }, "Cancel"));
  }

  function drawHead(force) {
    const data = { desk: last.desk, pm: last.pm, busy: last.pm_busy };
    if (!force && !changed("head", data)) return;
    const pm = last.pm;
    let looked = "No manager has been hired for this desk yet.";
    if (pm) {
      looked = pm.briefed ? `Looked ${pm.last_looked_age} ago` : "Not briefed yet";
      if (pm.status === "paused") looked = "Paused";
      if (pm.generation > 1) looked += `, manager number ${pm.generation}`;
    }
    replace(head,
      el("a", { class: "back", href: "#/" }, "All projects"),
      el("h1", { class: "project-title" }, last.desk.label),
      pm ? el("p", { class: "pm-line" },
        el("span", { class: "pm-name" }, pm.name),
        el("span", { class: "pm-voice" }, pm.voice)) : null,
      el("p", { class: "pm-meta" },
        el("span", {}, looked),
        pm && pm.failed_streak >= 2 ? el("span", { class: "tag tag-high" },
          `Last ${pm.failed_streak} sessions failed`) : null,
        briefControl(pm)));
    chatTitle.textContent = pm ? pm.name : "Chat";
    box.placeholder = pm ? `Ask ${pm.name}, or say what you want done` : "No manager yet";
  }

  // ── needs you / board / activity ──────────────────────────────────────────

  // "Re-sort": the manager goes through the cards under Needs you and turns
  // each into a step only you can take, a one-line decision, or a suggestion.
  function resortControl(pm) {
    if (!pm || pm.status !== "active" || !pm.briefed || !last.needs_you.length) return null;
    const go = el("button", { class: "btn btn-quiet btn-small", type: "button" },
      `Have ${pm.name} re-sort these`);
    go.addEventListener("click", () => act(go, async () => {
      await post(`/api/desk/projects/${desk}/manager/resort`);
      ctx.refreshNow();
    }, `${pm.name} is sorting the cards`));
    return go;
  }

  function drawSuggests(force) {
    const cards = last.suggests || [];
    if (!force && (isEditing(suggests) || !changed("suggests", cards))) return;
    suggests.hidden = !cards.length;
    const who = last.pm ? last.pm.name : "The manager";
    replace(suggests,
      el("h2", { class: "suggest-heading" }, `${who} suggests`),
      suggestionList(cards, state, suggestCtx, false));
  }

  function drawNeeds(force) {
    const data = { cards: last.needs_you, snoozed: last.snoozed_count, busy: last.pm_busy,
      pm: last.pm && last.pm.status };
    if (!force && (isEditing(needs) || !changed("needs", data))) return;
    const count = last.needs_you.length;
    needs.className = `project-needs${count ? " tray-hot" : ""}`;
    needs.hidden = !count && !last.snoozed_count;
    replace(needs,
      count ? el("h2", { class: "needs-title" },
        `${count} ${plural(count, "thing needs", "things need")} you here`) : null,
      count ? needsYouList(last.needs_you, state, cardCtx, false) : null,
      count && !last.pm_busy ? el("p", { class: "resort" }, resortControl(last.pm)) : null,
      last.snoozed_count ? el("p", { class: "fine" },
        `${last.snoozed_count} snoozed ${plural(last.snoozed_count, "item is", "items are")} hidden.`)
        : null);
  }

  function drawBoard(force) {
    const data = { w: last.working, b: last.blocked, d: last.delivered };
    if (!force && (isEditing(board) || !changed("board", data))) return;
    const pm = last.pm ? last.pm.name : "the manager";
    replace(board,
      column("Working", `No requests yet. Type one to ${pm}.`,
        last.working.map((c) => workCard(c, showItem))),
      column("Blocked", "Nothing is blocked.",
        last.blocked.map((c) => workCard(c, showItem))),
      column("Delivered", "Nothing delivered in the last 30 days.",
        last.delivered.map((d) => deliveryCard(d, state, boardCtx))));
  }

  function drawActivity() {
    if (!changed("activity", last.activity)) return;
    const commits = last.activity.commits.map((c) => el("li", { class: "line" },
      el("span", { class: "line-main" }, c.subject),
      el("span", { class: "fine" }, `${c.repo} ${c.sha}, ${c.author || "unknown"}, ${c.age} ago`)));
    const jobs = last.activity.jobs.map((j) => {
      const cost = money(j.cost_usd_list);
      const what = j.desk_mode ? `${j.kind} ${j.desk_mode}` : j.kind;
      return el("li", { class: "line" },
        el("a", { class: "line-main", href: `#/job/${j.id}` }, what),
        el("span", { class: `tag tag-${j.status}` }, j.status),
        el("span", { class: "fine" },
          `${j.age} ago${cost ? `, ${cost}` : ""}`),
        j.error ? el("span", { class: "fine line-error" }, j.error) : null);
    });
    const problems = (last.activity.problems || []).map((p) => el("p",
      { class: "fine line-error" },
      `Git history for ${p.repo} could not be refreshed, last seen ${p.age} ago: ${p.problem}`));
    replace(activity,
      el("h2", { class: "section-title" }, "Activity"),
      el("p", { class: "fine" },
        "Straight from git and the job queue, so it is current even when a card is not."),
      problems,
      el("div", { class: "activity-cols" },
        el("div", {},
          el("h3", { class: "column-title" }, "Commits"),
          commits.length ? el("ul", { class: "lines" }, commits)
            : el("p", { class: "empty" }, "No commits in the last 30 days.")),
        el("div", {},
          el("h3", { class: "column-title" }, "Jobs ",
            el("span", { class: "fine" }, "(costs are list-equivalent)")),
          jobs.length ? el("ul", { class: "lines" }, jobs)
            : el("p", { class: "empty" }, "No jobs in the last 7 days."))));
  }

  // ── chat ──────────────────────────────────────────────────────────────────

  function messageNode(m) {
    return el("li", { class: `msg msg-${m.author}` },
      el("p", { class: "msg-body" }, m.body),
      el("p", { class: "fine msg-meta" }, clock(m.created_at),
        m.author === "pm" && m.job_id
          ? [" ", el("a", { href: `#/job/${m.job_id}` }, "session log")] : null,
        m.author === "owner" && !m.answered ? " (not answered yet)" : null));
  }

  function drawChat() {
    const pm = last.pm;
    busy.hidden = !last.pm_busy;
    busy.textContent = pm ? `${pm.name} is working…` : "";
    const disabled = !pm || pm.status !== "active";
    box.disabled = disabled;
    send.disabled = disabled || state.sending;
    if (!changed("chat", last.messages)) return;
    const nearBottom = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 80;
    const first = !messages.firstChild;
    replace(messages, last.messages.length ? last.messages.map(messageNode)
      : el("li", { class: "empty" },
        pm ? `Nothing yet. Ask ${pm.name} a question, or say what you want done.`
          : "This desk has no manager yet."));
    if (first || nearBottom) messages.scrollTop = messages.scrollHeight;
  }

  async function submit(event) {
    event.preventDefault();
    const text = box.value.trim();
    if (!text || state.sending) return;
    state.sending = true;
    send.disabled = true;
    try {
      await post(`/api/desk/projects/${desk}/messages`, { body: text });
      box.value = "";
      ctx.refreshNow();
    } catch (err) {
      ctx.toast(err.message, "bad");
    } finally {
      state.sending = false;
      send.disabled = false;
      box.focus();
    }
  }

  form.addEventListener("submit", submit);
  box.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  // ── the item drawer follows the address ───────────────────────────────────

  function syncDrawer(itemId) {
    if (itemId === openId) return;
    if (drawer) drawer.close(true);
    drawer = null;
    openId = itemId;
    if (itemId) {
      drawer = openItem(itemId, {
        refreshNow: ctx.refreshNow,
        toast: ctx.toast,
        onClose: () => ctx.navigate(`#/p/${desk}`),
      });
    }
  }

  syncDrawer(params.item || null);

  return {
    async refresh() {
      last = await get(`/api/desk/projects/${desk}`);
      document.title = `${last.desk.label} on the Desk`;
      drawHead(false);
      drawNeeds(false);
      drawSuggests(false);
      drawBoard();
      drawActivity();
      drawChat();
      if (drawer) await drawer.refresh();
    },
    update(next) {
      syncDrawer(next.item || null);
    },
    unmount() {
      if (drawer) drawer.close(true);
      document.title = "Desk";
    },
  };
}

export function sameScreen(a, b) {
  return a.desk === b.desk;
}
