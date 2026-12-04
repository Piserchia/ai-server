// Home: the in-tray ("Needs you") on top, what the managers suggest doing
// themselves under it, then one line per project.

import { get, post } from "../api.js";
import { act, el, isEditing, memo, plural, replace, spell } from "../ui.js";
import { needsYouList, suggestionList } from "./cards.js";

function headline(count) {
  if (count === 0) return "Nothing needs you.";
  return `${spell(count)} ${plural(count, "thing needs", "things need")} you.`;
}

function deskLine(desk) {
  if (desk.working || desk.blocked || desk.shipped_7d) {
    return `${desk.working} working, ${desk.blocked} blocked, ${desk.shipped_7d} shipped this week`;
  }
  return desk.last_shipped_age
    ? `Idle. Last shipped ${desk.last_shipped_age} ago.`
    : "Idle. Nothing shipped yet.";
}

function dotClass(desk) {
  if (desk.blocked) return "dot dot-blocked";
  if (desk.working) return "dot dot-working";
  return "dot dot-idle";
}

export function mount(root, params, ctx) {
  const state = { expanded: new Set(), drafts: new Map(), confirming: null };
  const changed = memo();
  let last = null;

  const tray = el("section", { class: "tray", "aria-labelledby": "tray-title" });
  const suggests = el("section", { class: "suggest-tray", "aria-labelledby": "suggest-title" });
  suggests.hidden = true;
  const projects = el("section", { class: "projects", "aria-labelledby": "projects-title" });
  replace(root, tray, suggests, projects);

  const cardCtx = { refreshNow: ctx.refreshNow, redraw: () => drawTray(true) };
  const suggestCtx = { refreshNow: ctx.refreshNow, redraw: () => drawSuggests(true) };

  function drawSuggests(force) {
    if (!last) return;
    const cards = last.suggests || [];
    if (!force && (isEditing(suggests) || !changed("suggests", cards))) return;
    suggests.hidden = !cards.length;
    replace(suggests,
      el("h2", { id: "suggest-title", class: "suggest-heading" },
        `${spell(cards.length)} ${plural(cards.length, "suggestion", "suggestions")} `
        + "from your managers"),
      el("p", { class: "fine" },
        "Work a manager can do itself. Approve and it is carried out and checked like "
        + "any request; dismiss and it goes away."),
      suggestionList(cards, state, suggestCtx, true));
  }

  function drawTray(force) {
    if (!last) return;
    if (!force && (isEditing(tray) || !changed("tray", last.needs_you))) return;
    const count = last.needs_you.length;
    tray.className = `tray${count ? " tray-hot" : ""}`;
    replace(tray,
      el("h1", { id: "tray-title", class: "tray-title" }, headline(count)),
      count ? needsYouList(last.needs_you, state, cardCtx, true)
        : el("p", { class: "tray-empty" },
          "When a manager needs a decision, a credential or a step only you can take, "
          + "it lands here with the exact steps."));
  }

  function briefControl(desk) {
    const pm = desk.pm;
    if (!pm || pm.briefed || pm.status !== "active") return null;
    if (state.confirming !== desk.id) {
      return el("button", { class: "btn btn-quiet btn-small", type: "button",
        onClick: () => { state.confirming = desk.id; drawProjects(true); } },
        `Brief ${pm.name}`);
    }
    const start = el("button", { class: "btn btn-ink btn-small", type: "button" }, "Start");
    start.addEventListener("click", () => act(start, async () => {
      await post(`/api/desk/projects/${desk.id}/manager/intake`);
      state.confirming = null;
      ctx.refreshNow();
    }, `${pm.name} is reading ${desk.label}`));
    return el("span", { class: "confirm" },
      el("span", { class: "fine" },
        `${pm.name} reads the whole project once. That is one long session.`),
      start,
      el("button", { class: "btn btn-quiet btn-small", type: "button",
        onClick: () => { state.confirming = null; drawProjects(true); } }, "Cancel"));
  }

  function deskRow(desk) {
    const pm = desk.pm;
    let who = "No manager yet";
    if (pm) {
      who = pm.briefed ? `${pm.name}, looked ${pm.last_looked_age} ago`
        : `${pm.name}, not briefed yet`;
      if (pm.status === "paused") who = `${pm.name}, paused`;
    }
    return el("li", { class: "desk-row" },
      el("a", { class: "desk-link", href: `#/p/${desk.id}` },
        el("span", { class: dotClass(desk), "aria-hidden": "true" }),
        el("span", { class: "desk-name" }, desk.label),
        el("span", { class: "desk-line" }, deskLine(desk)),
        desk.needs_you ? el("span", { class: "tag tag-needs" },
          `${desk.needs_you} ${plural(desk.needs_you, "needs", "need")} you`) : null,
        desk.suggests ? el("span", { class: "tag tag-suggest" },
          `${desk.suggests} ${plural(desk.suggests, "suggestion", "suggestions")}`) : null,
        el("span", { class: "desk-who" }, who)),
      briefControl(desk));
  }

  function drawProjects(force) {
    if (!last) return;
    if (!force && !changed("projects", last.desks)) return;
    replace(projects,
      el("h2", { id: "projects-title", class: "section-title" }, "Projects"),
      el("ul", { class: "desk-list" }, last.desks.map(deskRow)),
      el("p", { class: "fine projects-foot" },
        "Counts come from each manager's board. Dollar figures anywhere on the Desk are "
        + "list-equivalent estimates of subscription use, never a bill."));
  }

  return {
    async refresh() {
      last = await get("/api/desk/home");
      ctx.showFleet(last.fleet);
      drawTray(false);
      drawSuggests(false);
      drawProjects(false);
    },
    unmount() {},
  };
}
