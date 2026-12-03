// Job: one server job — status, lane, list-equivalent cost and its last
// audit events. Reads the existing job-detail endpoint; refreshes every five
// seconds until the job has finished.

import { get } from "../api.js";
import { clock, el, memo, money, replace } from "../ui.js";

const TERMINAL = new Set(["completed", "failed", "cancelled"]);
const SHOWN_EVENTS = 40;
const PREVIEW_KEYS = ["text", "preview", "summary", "error", "reason", "tool", "command"];

function preview(event) {
  for (const key of PREVIEW_KEYS) {
    const value = event[key];
    if (typeof value === "string" && value.trim()) return value.trim().slice(0, 240);
  }
  return "";
}

function fact(label, value) {
  if (value === null || value === undefined || value === "") return null;
  return [el("dt", {}, label), el("dd", {}, String(value))];
}

export function mount(root, params, ctx) {
  const changed = memo();
  const view = el("div", { class: "job" }, el("p", { class: "empty" }, "Loading…"));
  replace(root, view);
  let finished = false;

  function draw(data) {
    const job = data.job;
    const events = (data.audit || []).slice(-SHOWN_EVENTS);
    const lane = job.resolved_provider && job.resolved_model
      ? `${job.resolved_provider}/${job.resolved_model}` : (job.resolved_model || null);
    const result = job.result && typeof job.result.summary === "string"
      ? job.result.summary : null;
    const cost = money(job.cost_usd_list);
    replace(view,
      el("a", { class: "back", href: "#/", onClick: (event) => {
        if (window.history.length > 1) { event.preventDefault(); window.history.back(); }
      } }, "Back"),
      el("h1", { class: "project-title" }, job.resolved_skill || job.kind),
      el("p", { class: "pm-meta" },
        el("span", { class: `tag tag-${job.status}` }, job.status),
        job.terminal_reason && job.terminal_reason !== "ok"
          ? el("span", { class: "fine" }, job.terminal_reason) : null),
      el("p", { class: "job-description" }, job.description),
      el("dl", { class: "facts" },
        fact("Model", lane),
        fact("Cost, list-equivalent", cost),
        fact("Turns", job.num_turns),
        fact("Started", clock(job.started_at)),
        fact("Finished", clock(job.completed_at)),
        fact("Job id", job.id)),
      job.error_message ? el("section", { class: "drawer-part" },
        el("h2", { class: "column-title" }, "What went wrong"),
        el("p", { class: "line-error" }, job.error_message)) : null,
      result ? el("section", { class: "drawer-part" },
        el("h2", { class: "column-title" }, "What it reported"),
        el("p", { class: "job-summary" }, result)) : null,
      el("section", { class: "drawer-part" },
        el("h2", { class: "column-title" }, `Last ${events.length} events`),
        events.length ? el("ol", { class: "events" }, events.map((event) =>
          el("li", {},
            el("span", { class: "event-time" }, clock(event.ts || event.timestamp)),
            el("span", { class: "event-kind" }, event.kind || event.event || "event"),
            el("span", { class: "event-text" }, preview(event)))))
          : el("p", { class: "empty" }, "No events recorded yet.")));
  }

  return {
    interval: 5000,
    async refresh() {
      if (finished) return;
      const data = await get(`/api/jobs/${params.id}`);
      if (changed("job", data)) draw(data);
      finished = TERMINAL.has(data.job.status);
      document.title = `${data.job.kind} ${data.job.status}`;
    },
    unmount() {
      document.title = "Desk";
    },
  };
}
