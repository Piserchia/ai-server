// Drive the Desk app in headless Chrome over the DevTools protocol and check
// what a screenshot cannot: clicks, a draft surviving a refresh, sending a
// message, the drawer, hostile text rendered as text, and losing the server.
//
// Not part of pytest (it needs Chrome, Node 22+ and a running demo gateway).
// Run it after changing anything under desk_app/:
//
//   createdb aiserver_desk_demo_ui
//   export POSTGRES_DSN='postgresql+asyncpg://<user>@localhost:5432/aiserver_desk_demo_ui'
//   python scripts/desk-demo-seed.py            # a FRESH seed: the checks count cards
//   python scripts/desk-demo-server.py 8097 &   # demo database + in-memory Redis
//   node scripts/desk-drive.mjs http://127.0.0.1:8097 /tmp/desk-shots
//   dropdb aiserver_desk_demo_ui
//
// The script changes the demo data (it answers and snoozes cards, posts
// messages), so re-seed an emptied database before running it again.

import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2];
const SHOTS = process.argv[3];
if (!BASE || !SHOTS) {
  console.error("usage: node scripts/desk-drive.mjs <base url> <screenshots dir>");
  process.exit(2);
}
mkdirSync(SHOTS, { recursive: true });
const PROFILE = mkdtempSync(join(tmpdir(), "desk-drive-"));
const CHROME = process.env.CHROME_BIN
  || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PORT = 9333;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const chrome = spawn(CHROME, [
  "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
  `--remote-debugging-port=${PORT}`, `--user-data-dir=${PROFILE}`,
  "--window-size=1280,1000", "--blink-settings=preferredColorScheme=1", "about:blank",
], { stdio: "ignore" });

let ws;
let nextId = 1;
const pending = new Map();
const problems = [];
const results = [];

function send(method, params = {}) {
  const id = nextId++;
  ws.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}

async function evaluate(expression) {
  const out = await send("Runtime.evaluate",
    { expression, awaitPromise: true, returnByValue: true });
  if (out.exceptionDetails) {
    throw new Error(`page threw: ${out.exceptionDetails.exception?.description
      || out.exceptionDetails.text}`);
  }
  return out.result.value;
}

async function waitFor(expression, what, timeout = 15000) {
  const start = Date.now();
  for (;;) {
    if (await evaluate(`Boolean(${expression})`)) return;
    if (Date.now() - start > timeout) throw new Error(`timed out waiting for ${what}`);
    await sleep(150);
  }
}

async function shot(name) {
  const { data } = await send("Page.captureScreenshot", { format: "png" });
  writeFileSync(`${SHOTS}/${name}.png`, Buffer.from(data, "base64"));
}

function check(name, ok, detail = "") {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `  — ${detail}` : ""}`);
}

const text = (sel) => `(document.querySelector(${JSON.stringify(sel)})?.textContent || "")`;
const click = (sel) => evaluate(`document.querySelector(${JSON.stringify(sel)}).click()`);
function clickButton(label, scope = "document") {
  return evaluate(`(() => {
    const b = [...${scope}.querySelectorAll("button")].find((x) => x.textContent.trim() === ${JSON.stringify(label)});
    if (!b) throw new Error("no button " + ${JSON.stringify(label)});
    b.click();
  })()`);
}

async function main() {
  let target = null;
  for (let i = 0; i < 60 && !target; i++) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
      target = list.find((t) => t.type === "page");
    } catch (e) { /* not up yet */ }
    if (!target) await sleep(200);
  }
  if (!target) throw new Error("chrome did not start");
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve) => ws.addEventListener("open", resolve));
  ws.addEventListener("message", (event) => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(msg.error.message)); else resolve(msg.result);
    } else if (msg.method === "Runtime.exceptionThrown") {
      problems.push(`exception: ${msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text}`);
    } else if (msg.method === "Runtime.consoleAPICalled" && msg.params.type === "error") {
      problems.push(`console.error: ${msg.params.args.map((a) => a.value ?? a.description).join(" ")}`);
    } else if (msg.method === "Log.entryAdded" && msg.params.entry.level === "error") {
      problems.push(`log: ${msg.params.entry.text} ${msg.params.entry.url || ""}`);
    }
  });
  await send("Runtime.enable");
  await send("Log.enable");
  await send("Page.enable");
  await send("Network.enable");

  // ── Home ────────────────────────────────────────────────────────────────
  await send("Page.navigate", { url: `${BASE}/desk#/` });
  await waitFor(`document.querySelectorAll(".slips > li").length === 5`, "five slips");
  check("home headline", await evaluate(text(".tray-title")) === "Five things need you.",
    await evaluate(text(".tray-title")));
  check("eight project rows",
    await evaluate(`document.querySelectorAll(".desk-row").length`) === 8);

  await clickButton("Open steps");
  await waitFor(`document.querySelector(".slip-detail")`, "an open slip");
  const steps = await evaluate(`document.querySelectorAll(".slip-detail .steps li").length`);
  check("first slip opens with its steps", steps >= 3, `${steps} steps`);
  const copies = await evaluate(`[document.querySelectorAll(".slip-detail .steps code").length,
    [...document.querySelectorAll(".slip-detail .steps button")].filter((b) => b.textContent === "Copy").length]`);
  check("only text meant to be copied gets a Copy button",
    copies[0] === 2 && copies[1] === 2, `code spans ${copies[0]}, copy buttons ${copies[1]}`);
  check("toggle says Close and is marked expanded",
    await evaluate(`document.querySelector(".slip-toggle").getAttribute("aria-expanded")`) === "true");
  await shot("drive-1-slip-open");

  // the question slip: type a draft, then sit through a poll
  await clickButton("Answer");
  await waitFor(`document.querySelector(".answer-box")`, "the answer box");
  await evaluate(`(() => { const b = document.querySelector(".answer-box"); b.focus();
    b.value = "Keep 25% and leave the flag on."; b.dispatchEvent(new Event("input", {bubbles: true})); })()`);
  await sleep(9500);
  check("draft and focus survive a poll",
    await evaluate(`document.querySelector(".answer-box")?.value`) === "Keep 25% and leave the flag on."
      && await evaluate(`document.activeElement === document.querySelector(".answer-box")`));
  check("both slips still open after a poll",
    await evaluate(`document.querySelectorAll(".slip-detail").length`) === 2);
  await clickButton("Send answer");
  await waitFor(`document.querySelectorAll(".slips > li").length === 4`, "four slips after answering");
  check("answering removes the card", await evaluate(text(".tray-title")) === "Four things need you.",
    await evaluate(text(".tray-title")));
  check("a toast confirms it", (await evaluate(text("#toasts"))).includes("Answer sent"));

  await clickButton("Snooze 3 days");
  await waitFor(`document.querySelectorAll(".slips > li").length === 3`, "three slips after snoozing");
  check("snoozing hides the card", await evaluate(text(".tray-title")) === "Three things need you.");

  // ── Project ─────────────────────────────────────────────────────────────
  await click(`a.desk-link[href="#/p/atlas"]`);
  await waitFor(`document.querySelectorAll(".msgs .msg").length >= 4`, "the chat");
  check("project title", await evaluate(text(".project-title")) === "Atlas");
  check("manager voice is shown", (await evaluate(text(".pm-voice"))).startsWith("Dry."));
  check("the answer from Home reached the chat",
    (await evaluate(text(".msgs"))).includes("Keep 25% and leave the flag on."));
  const before = await evaluate(`document.querySelectorAll(".msgs .msg").length`);

  const hostile = "<img src=x onerror=window.__pwned=1> <b>bold?</b>";
  await evaluate(`(() => { const b = document.querySelector(".composer-box"); b.focus(); b.value = ${JSON.stringify(hostile)};
    b.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true, cancelable: true})); })()`);
  await waitFor(`document.querySelectorAll(".msgs .msg").length > ${before}`, "the sent message");
  check("Enter sends; markup arrives as text",
    (await evaluate(`[...document.querySelectorAll(".msgs .msg-owner .msg-body")].at(-1).textContent`)) === hostile);
  check("no element was created from it, nothing ran",
    await evaluate(`document.querySelector(".msgs img, .msgs b") === null && window.__pwned === undefined`));
  check("composer is cleared and refocused",
    await evaluate(`document.querySelector(".composer-box").value === "" && document.activeElement === document.querySelector(".composer-box")`));
  check("the manager is shown as working",
    await evaluate(`!document.querySelector(".busy").hidden`)
      && (await evaluate(text(".busy"))).includes("Ledger is working"));
  check("the new message is marked unanswered",
    (await evaluate(`[...document.querySelectorAll(".msgs .msg-owner .msg-meta")].at(-1).textContent`)).includes("not answered yet"));

  // drawer: a draft in the composer must survive opening and closing a card
  await evaluate(`(() => { const b = document.querySelector(".composer-box"); b.value = "half a thought"; })()`);
  await evaluate(`[...document.querySelectorAll("button.card")].find((b) => b.textContent.includes("Weekly drawdown")).click()`);
  await waitFor(`document.querySelector(".drawer-title")`, "the drawer");
  check("card opens in a drawer and the address says so",
    (await evaluate(text(".drawer-title"))).includes("Weekly drawdown")
      && (await evaluate(`location.hash`)).includes("/i/"));
  check("drawer shows the owner's words, plan and criteria",
    (await evaluate(text(".drawer-panel"))).includes("back to January")
      && await evaluate(`document.querySelectorAll(".drawer-panel ol li").length`) === 3
      && await evaluate(`document.querySelectorAll(".drawer-panel ul.criteria li").length`) === 3);
  await shot("drive-2-drawer");
  await evaluate(`document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}))`);
  await waitFor(`!document.querySelector(".drawer-panel")`, "the drawer to close");
  check("Escape closes it, the address goes back, the draft is kept",
    await evaluate(`location.hash`) === "#/p/atlas"
      && await evaluate(`document.querySelector(".composer-box").value`) === "half a thought");

  // ── losing the server ───────────────────────────────────────────────────
  await send("Network.emulateNetworkConditions",
    { offline: true, latency: 0, downloadThroughput: 0, uploadThroughput: 0 });
  await waitFor(`!document.getElementById("notice").hidden`, "the lost-contact notice", 20000);
  check("lost contact is said once, quietly, and the board stays",
    (await evaluate(text("#notice"))).includes("Lost contact")
      && await evaluate(`document.querySelectorAll("button.card").length`) >= 4);
  await send("Network.emulateNetworkConditions",
    { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
  await waitFor(`document.getElementById("notice").hidden`, "the notice to clear", 20000);
  check("the notice clears when the server is back", true);

  // ── Job ─────────────────────────────────────────────────────────────────
  await evaluate(`[...document.querySelectorAll(".lines a")].find((a) => a.textContent === "atlas-build").click()`);
  await waitFor(`document.querySelector(".facts")`, "the job screen");
  check("job screen shows list-equivalent cost",
    (await evaluate(text(".facts"))).includes("Cost, list-equivalent$4.37"));
  await evaluate(`history.back()`);
  await waitFor(`document.querySelector(".board") && ${text(".project-title")} === "Atlas"`,
    "back on the project");
  check("Back returns to the project", await evaluate(`location.hash`) === "#/p/atlas");

  // ── an address that does not exist ──────────────────────────────────────
  await evaluate(`location.hash = "#/p/no-such-desk"`);
  await waitFor(`!document.getElementById("notice").hidden`, "the unknown-desk notice");
  check("an unknown project says so in a sentence",
    (await evaluate(text("#notice"))).includes("There is no desk called"));
  await evaluate(`location.hash = "#/nonsense/route"`);
  await waitFor(`location.hash === "#/"`, "the fallback to Home");
  check("a nonsense address falls back to Home", true);

  // Expected noise: the browser itself logs the requests we deliberately
  // failed (offline) and the 404 for the unknown desk.
  const real = problems.filter((p) => !/ERR_INTERNET_DISCONNECTED|404 \(Not Found\)|no-such-desk/.test(p));
  check("no script errors in the console", real.length === 0, real.slice(0, 3).join(" | "));
}

main()
  .catch((err) => { check("driver", false, err.message); })
  .finally(() => {
    try { ws?.close(); } catch (e) { /* closing anyway */ }
    chrome.kill();
    const failed = results.filter((r) => !r.ok).length;
    console.log(`\n${results.length - failed} passed, ${failed} failed`);
    process.exit(failed ? 1 : 0);
  });
