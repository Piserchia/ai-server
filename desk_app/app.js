// The Desk app. Build-less ES modules: a hash router, one polling loop for
// the screen in view, and the strip that says what can run right now.
//
//   #/                      Home: "Needs you", then one line per project
//   #/p/<desk>              a project: board, activity, chat with its manager
//   #/p/<desk>/i/<card id>  the same, with one card open in a drawer
//   #/job/<job id>          one server job

import { get } from "./api.js";
import { clock, el, money, replace, toast } from "./ui.js";
import * as home from "./views/home.js";
import * as job from "./views/job.js";
import * as project from "./views/project.js";

const POLL_MS = 8000;
const FLEET_MS = 60000;

const main = document.getElementById("main");
const notice = document.getElementById("notice");
const fleetBar = document.getElementById("fleet");

const ROUTES = [
  { pattern: /^\/?$/, view: home, params: () => ({}) },
  { pattern: /^\/p\/([a-z][a-z0-9-]{1,31})(?:\/i\/([0-9a-f-]{36}))?\/?$/, view: project,
    params: (m) => ({ desk: m[1], item: m[2] || null }) },
  { pattern: /^\/job\/([0-9a-f-]{8,36})\/?$/, view: job, params: (m) => ({ id: m[1] }) },
];

let current = null;      // { view, params, instance, token }
let wake = null;         // resolves the loop's wait early

function match(hash) {
  const path = hash.replace(/^#/, "") || "/";
  for (const route of ROUTES) {
    const found = route.pattern.exec(path);
    if (found) return { view: route.view, params: route.params(found) };
  }
  return null;
}

function setNotice(text) {
  notice.hidden = !text;
  notice.textContent = text || "";
}

function refreshNow() {
  if (wake) wake();
}

// ── fleet strip ─────────────────────────────────────────────────────────────

function lamp(state, text) {
  return el("span", { class: "lamp" },
    el("span", { class: `dot dot-lamp-${state}`, "aria-hidden": "true" }), text);
}

function showFleet(fleet) {
  if (!fleet) return;
  const claude = fleet.claude.state === "ok"
    ? lamp("ok", fleet.claude.queue
      ? `Claude ready, ${fleet.claude.queue} in the queue` : "Claude ready")
    : lamp("paused", fleet.claude.paused_until
      ? `Claude paused until ${clock(fleet.claude.paused_until)}` : "Claude paused");
  const gpt = lamp(fleet.gpt.state === "on" ? "ok" : fleet.gpt.state,
    `GPT ${fleet.gpt.state}`);
  const grok = lamp(fleet.grok.state === "on" ? "ok" : "off", `Grok ${fleet.grok.state}`);
  replace(fleetBar, claude, gpt, grok,
    el("span", { class: "lamp lamp-budget" },
      `Desk overhead ${money(fleet.overhead.week_usd)} of `
      + `${money(fleet.overhead.budget_usd)} this week, list-equivalent`),
    fleet.work && fleet.work.week_usd > 0 ? el("span", { class: "lamp lamp-budget" },
      `Requested work ${money(fleet.work.week_usd)} this week, list-equivalent`) : null);
  fleetBar.title = "Overhead is the managers' and evaluators' own sessions; requested "
    + "work is the workers building what you asked for. Both are estimates of "
    + "subscription use at list prices, never a bill.";
  document.body.classList.toggle("desk-off", !fleet.desk_enabled);
}

async function fleetLoop() {
  for (;;) {
    if (!document.hidden && (!current || current.view !== home)) {
      try {
        showFleet(await get("/api/desk/fleet"));
      } catch (err) {
        // The screen's own loop reports lost contact; stay quiet here.
      }
    }
    await new Promise((resolve) => window.setTimeout(resolve, FLEET_MS));
  }
}

// ── the screen in view ──────────────────────────────────────────────────────

function wait(ms) {
  return new Promise((resolve) => {
    const timer = window.setTimeout(done, ms);
    function done() {
      window.clearTimeout(timer);
      if (wake === done) wake = null;   // a newer screen may own `wake` by now
      resolve();
    }
    wake = done;
  });
}

async function loop(token) {
  while (current && current.token === token) {
    if (!document.hidden) {
      try {
        await current.instance.refresh();
        if (current && current.token === token) {
          setNotice(document.body.classList.contains("desk-off")
            ? "The Desk is switched off (DESK_ENABLED=0). You can read it, but not change it."
            : null);
        }
      } catch (err) {
        if (current && current.token === token) {
          setNotice(err.offline ? "Lost contact with the server. Retrying…" : err.message);
        }
      }
    }
    if (!current || current.token !== token) return;
    await wait(current.instance.interval || POLL_MS);
  }
}

const ctx = {
  refreshNow,
  showFleet,
  toast,
  navigate(hash) {
    if (window.location.hash !== hash) window.location.hash = hash;
  },
};

function route() {
  const found = match(window.location.hash);
  if (!found) {
    window.location.hash = "#/";
    return;
  }
  if (current && current.view === found.view && current.instance.update
      && found.view.sameScreen && found.view.sameScreen(current.params, found.params)) {
    current.params = found.params;
    current.instance.update(found.params);
    return;
  }
  if (current) current.instance.unmount();
  setNotice(null);
  const token = Symbol("screen");
  replace(main, el("p", { class: "empty" }, "Loading…"));
  const instance = found.view.mount(main, found.params, ctx);
  current = { view: found.view, params: found.params, instance, token };
  window.scrollTo(0, 0);
  loop(token);
}

window.addEventListener("hashchange", route);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refreshNow();
});

route();
fleetLoop();
