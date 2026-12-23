import { api, dialog, failure, h, note, number, plural, swap, tag } from "./ui.js";
import { drawShell, refresh } from "./app.js";

const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

export function reportView(report) {
  const tables = Object.keys(report.row_counts);
  const failed = report.checks.filter((c) => c.status === "fail");
  const skipped = report.checks.filter((c) => c.status === "not checked");
  return h("div", { class: "stack" },
    failed.length ? note("bad", `${plural(failed.length, "constraint is", "constraints are")} violated.`)
      : note("ok", `${plural(report.checks.length - skipped.length, "constraint")} checked, no violations.`),
    failed.length > 0 && h("ul", null, failed.map((c) => h("li", null, h("code", null, c.table), ` ${c.rule}: ${plural(c.violations, "row")}`))),
    skipped.length > 0 && h("div", { class: "note warn" }, h("p", null, "Not checked, because they were not understood:"),
      h("ul", null, skipped.map((c) => h("li", null, h("code", null, c.table), ` ${c.rule}`)))),
    h("div", { class: "box scroll short" }, h("table", { class: "data" },
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Table"), h("th", { scope: "col", class: "num" }, "Rows"), h("th", { scope: "col" }, "Constraints"))),
      h("tbody", null, tables.map((name) => {
        const mine = report.checks.filter((c) => c.table === name);
        const bad = mine.filter((c) => c.status === "fail").length;
        return h("tr", null, h("td", { class: "mono" }, name), h("td", { class: "num" }, number(report.row_counts[name])),
          h("td", null, bad ? tag(`${bad} failed`, "bad") : tag(`${mine.filter((c) => c.status === "pass").length} passed`, "ok")));
      })))));
}

/** Follow a job inside a dialog. Closing the dialog leaves the job running. */
export async function follow(view, job, done) {
  const bar = h("progress", { "aria-label": "Progress" });
  if (job.total) { bar.max = job.total; bar.value = 0; }
  const text = h("p", { class: "muted", role: "status" }, "Starting…");
  const cancel = h("button", { class: "btn", type: "button", onclick() {
    cancel.disabled = true;
    api("jobs/cancel", { id: job.id });
  } }, "Cancel");
  swap(view.body, bar, text, h("div", { class: "actions" }, job.kind !== "verify" && cancel));
  while (job.status === "running") {
    await pause(200);
    try { job = await api("jobs/get", { id: job.id }); } catch (error) { swap(view.body, failure(error)); return; }
    if (job.total) bar.value = job.done;
    text.textContent = job.kind === "verify" ? "Checking constraints…"
      : job.total && job.done >= job.total ? "Finishing…" : `${number(job.done)} of ${number(job.total)} rows · ${job.table}`;
  }
  await refresh();
  drawShell();
  const close = h("button", { class: "btn", type: "button", onclick: view.close }, "Close");
  if (job.status !== "done") {
    swap(view.body, job.status === "cancelled" ? note("warn", job.error.message) : failure(job.error), h("div", { class: "actions" }, close));
  } else {
    swap(view.body, done(job, close));
  }
  close.focus();
}

export async function verifyDialog(onclose) {
  const view = dialog("Verify constraints", onclose);
  try {
    const job = await api("jobs/start", { kind: "verify" });
    await follow(view, job, (finished, close) => [reportView(finished.result.report), h("div", { class: "actions" }, close)]);
  } catch (error) {
    swap(view.body, failure(error));
  }
}
