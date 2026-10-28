"""Generate the self-contained operator-board demo (demo/index.html).

No external assets, no network calls: open the file and it works. The alert actions in the
board are real state transitions on a client-side copy of the same lifecycle the engine
implements (acknowledge -> action -> close, or dismiss with a reason code), because the point
being demonstrated is that an alert cannot simply be swiped away.

Usage:
    python3 tools/build_demo.py [--scenario riverside-morning|quiet-site] [--out demo/index.html]
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine.engine import Engine  # noqa: E402
from engine.report import build_payload  # noqa: E402
from engine.rules import load_rules  # noqa: E402
from engine.runner import run_frames  # noqa: E402
from engine.scenarios import quiet_site, riverside_morning  # noqa: E402
from engine.site import load_site  # noqa: E402

SCENARIOS = {"riverside-morning": riverside_morning, "quiet-site": quiet_site}

CSS = """
:root {
  --bg: #0d1117; --panel: #151b23; --panel-2: #1b232d; --line: #2a3441;
  --text: #e6edf3; --muted: #8b98a5; --dim: #5d6b7a;
  --p1: #f85149; --p2: #d29922; --p3: #3fb950; --info: #58a6ff;
  --accent: #7ee787;
}
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  background: var(--bg); color: var(--text);
  font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  padding: 24px; max-width: 1280px; margin: 0 auto;
}
h1 { font-size: 20px; font-weight: 650; margin: 0 0 4px; letter-spacing: -0.01em; }
h2 { font-size: 13px; font-weight: 650; text-transform: uppercase; letter-spacing: 0.08em;
     color: var(--muted); margin: 32px 0 12px; }
a { color: var(--info); text-decoration: none; }
code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
.sub { color: var(--muted); font-size: 13px; margin: 0 0 4px; }
.banner {
  background: #1c2128; border: 1px solid var(--line); border-left: 3px solid var(--info);
  border-radius: 6px; padding: 10px 14px; margin: 18px 0 0; font-size: 12.5px; color: var(--muted);
}
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px; margin-top: 16px; }
.kpi { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 12px 14px; }
.kpi .v { font-size: 22px; font-weight: 650; letter-spacing: -0.02em; }
.kpi .l { font-size: 11px; text-transform: uppercase; letter-spacing: 0.07em; color: var(--muted); margin-top: 2px; }
.grid { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(0, 1fr); gap: 18px; align-items: start; }
@media (max-width: 940px) { .grid { grid-template-columns: 1fr; } }
.card {
  background: var(--panel); border: 1px solid var(--line); border-radius: 8px;
  padding: 14px 16px; margin-bottom: 12px;
}
.card.p1 { border-left: 3px solid var(--p1); }
.card.p2 { border-left: 3px solid var(--p2); }
.card.p3 { border-left: 3px solid var(--p3); }
.card.sys { border-left: 3px solid var(--dim); }
.card.done { opacity: 0.62; }
.row { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.pill {
  font-size: 10.5px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase;
  padding: 2px 7px; border-radius: 999px; border: 1px solid currentColor;
}
.pill.p1 { color: var(--p1); } .pill.p2 { color: var(--p2); } .pill.p3 { color: var(--p3); }
.pill.sys { color: var(--muted); }
.pill.status { color: var(--info); border-color: var(--line); background: var(--panel-2); }
.pill.basis { color: var(--muted); border-color: var(--line); }
.pill.basis.standard { color: var(--accent); }
.desc { margin: 8px 0 10px; font-size: 14px; }
.meta { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 6px 14px;
        font-size: 12px; color: var(--muted); }
.meta b { color: var(--text); font-weight: 550; }
.evidence { display: flex; gap: 12px; margin: 12px 0 10px; align-items: stretch; }
svg.view { background: #0a0e14; border: 1px solid var(--line); border-radius: 6px; width: 100%; max-width: 340px; height: auto; }
.audit { font-size: 11.5px; color: var(--muted); border-top: 1px dashed var(--line); padding-top: 8px; margin-top: 10px; }
.audit div { margin: 2px 0; }
.actions { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 10px; }
button {
  font: inherit; font-size: 12px; padding: 5px 10px; border-radius: 6px; cursor: pointer;
  background: var(--panel-2); color: var(--text); border: 1px solid var(--line);
}
button:hover { border-color: var(--muted); }
button.primary { border-color: #2ea043; color: #7ee787; }
button.danger { border-color: #6e2a26; color: #ff9d95; }
select { font: inherit; font-size: 12px; padding: 5px 8px; border-radius: 6px;
         background: var(--panel-2); color: var(--text); border: 1px solid var(--line); }
table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
th { text-align: left; font-weight: 600; color: var(--muted); font-size: 11px;
     text-transform: uppercase; letter-spacing: 0.06em; padding: 6px 8px; border-bottom: 1px solid var(--line); }
td { padding: 7px 8px; border-bottom: 1px solid #1f2732; vertical-align: top; }
tr:last-child td { border-bottom: none; }
.muted { color: var(--muted); }
.dim { color: var(--dim); }
.bar { height: 6px; background: #0a0e14; border-radius: 3px; overflow: hidden; margin-top: 6px; position: relative; }
.bar > span { display: block; height: 100%; background: var(--info); }
.bar.fail > span { background: var(--p1); }
.bar .gate { position: absolute; top: -2px; bottom: -2px; width: 1px; background: var(--muted); left: 60%; }
.empty { color: var(--muted); font-size: 13px; padding: 10px 0; }
.note { font-size: 12px; color: var(--dim); margin-top: 8px; }
footer { margin-top: 40px; padding-top: 16px; border-top: 1px solid var(--line);
         color: var(--dim); font-size: 12px; }
"""

JS = r"""
const DATA = window.__DATA__;
const REASONS = ["false_positive_occlusion","false_positive_lighting","false_positive_zone_polygon",
                 "false_positive_model","legitimate_exception","already_corrected","duplicate","other"];

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c => (
    {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}

function viewSvg(ev) {
  // A schematic evidence frame: zone band, subject box, calibration grid. Deliberately not a
  // photo -- this demo ships no footage.
  const bb = ev.bbox;
  let box = "";
  if (bb) {
    const x = 40 + (bb[0] % 260), y = 40 + (bb[1] % 60);
    const w = Math.max(14, Math.min(60, (bb[2]-bb[0]) / 3));
    const h = Math.max(20, Math.min(110, (bb[3]-bb[1]) / 3));
    box = `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="none" stroke="#7ee787" stroke-width="1.5"/>
           <text x="${x}" y="${y-4}" fill="#7ee787" font-size="8">${esc(ev.rule_id.split('.').pop())}</text>`;
  }
  return `<svg class="view" viewBox="0 0 320 180" role="img" aria-label="schematic evidence frame">
    <defs><pattern id="g" width="20" height="20" patternUnits="userSpaceOnUse">
      <path d="M20 0H0V20" fill="none" stroke="#182029" stroke-width="1"/></pattern></defs>
    <rect width="320" height="180" fill="url(#g)"/>
    <polygon points="20,60 300,40 300,170 20,170" fill="#58a6ff" opacity="0.07"
             stroke="#58a6ff" stroke-width="1" stroke-dasharray="4 3"/>
    <text x="24" y="56" fill="#58a6ff" font-size="8">${esc(ev.zone || "no zone")}</text>
    ${box}
    <text x="24" y="170" fill="#5d6b7a" font-size="8">${esc(ev.camera)}  ·  t+${esc(ev.ts_label)}</text>
  </svg>`;
}

function obsList(ev) {
  const o = ev.observability || {};
  const bits = Object.entries(o).map(([k, v]) => `${esc(k)}=<b>${esc(v)}</b>`).join("  ");
  return bits ? `<div class="meta" style="grid-template-columns:1fr"><span>${bits}</span></div>` : "";
}

function renderEvent(ev) {
  const done = ev.status === "closed" || ev.status === "dismissed";
  const cls = ev.rule_id.startsWith("system.") ? "sys" : ev.severity.toLowerCase();
  const audit = ev.audit.map(a =>
    `<div>${esc(a.at)} · <b>${esc(a.action)}</b> · ${esc(a.actor)}${a.detail ? " — " + esc(a.detail) : ""}</div>`
  ).join("");
  const actions = done ? "" : `
    <div class="actions">
      <button class="primary" data-act="ack" data-id="${esc(ev.event_id)}">Acknowledge</button>
      <button data-act="action" data-id="${esc(ev.event_id)}">Record corrective action</button>
      <button data-act="close" data-id="${esc(ev.event_id)}">Close</button>
      <select data-role="reason" data-id="${esc(ev.event_id)}">
        <option value="">Dismiss reason…</option>
        ${REASONS.map(r => `<option value="${r}">${r.replace(/_/g," ")}</option>`).join("")}
      </select>
      <button class="danger" data-act="dismiss" data-id="${esc(ev.event_id)}">Dismiss</button>
    </div>`;
  return `<div class="card ${cls} ${done ? "done" : ""}">
    <div class="row">
      <span class="pill ${cls}">${esc(ev.rule_id.startsWith("system.") ? "SYSTEM" : ev.severity)}</span>
      <strong>${esc(ev.description)}</strong>
      <span class="pill status">${esc(ev.status)}</span>
      ${ev.escalated ? '<span class="pill p1">escalated</span>' : ''}
      <span class="pill basis ${esc(ev.basis)}">${esc(ev.basis.replace("_"," "))}</span>
    </div>
    <div class="evidence">
      ${viewSvg(ev)}
      <div style="flex:1">
        <div class="meta">
          <span>camera <b>${esc(ev.camera)}</b></span>
          <span>zone <b>${esc(ev.zone || "—")}</b></span>
          <span>confidence <b>${esc(ev.confidence)}</b></span>
          <span>confirmed in <b>${esc(ev.confirmed_in_s)}s</b></span>
          <span>duration <b>${esc(ev.duration_s)}s</b></span>
          <span>rule <b>${esc(ev.rule_id)}</b></span>
        </div>
        ${obsList(ev)}
      </div>
    </div>
    ${actions}
    <div class="audit">${audit}</div>
  </div>`;
}

function renderDeclined(items) {
  if (!items.length) return `<div class="empty">Nothing was declined in this scenario.</div>`;
  const rows = items.map(d => `<tr>
      <td><code>${esc(d.rule_id)}</code></td>
      <td><b>${esc(d.reason.replace(/_/g," "))}</b><div class="note">${esc(d.explanation)}</div></td>
      <td style="white-space:nowrap">${esc(d.count)}</td>
      <td class="muted">${esc(d.cameras)}</td>
    </tr>`).join("");
  return `<table><thead><tr><th>Rule</th><th>Why it declined</th><th>Frames</th><th>Cameras</th></tr></thead>
    <tbody>${rows}</tbody></table>`;
}

function renderCoverage(items) {
  return items.map(c => {
    const pct = c.coverage == null ? 0 : Math.round(c.coverage * 100);
    const fail = c.coverage != null && c.coverage < 0.6;
    const reasons = Object.entries(c.by_reason).slice(0,3)
      .map(([r,n]) => `${r.replace(/_/g," ")} ×${n}`).join(", ");
    return `<div class="card">
      <div class="row"><strong>${esc(c.camera)}</strong>
        <span class="muted">${esc(c.name)}</span>
        <span class="pill basis">grade ${esc(c.grade)}</span>
        <span class="pill basis">${c.calibrated ? "calibrated" : "no homography"}</span>
        <span style="margin-left:auto">${pct}% classifiable</span>
      </div>
      <div class="bar ${fail ? "fail" : ""}"><span style="width:${pct}%"></span><i class="gate"></i></div>
      <div class="note">${esc(c.classifiable)} of ${esc(c.total)} assessments could be decided.
        ${fail ? "<b>Below the 60% gate — this camera is not adequate for its job.</b>" : ""}
        ${reasons ? "<br>unknown: " + esc(reasons) : ""}</div>
    </div>`;
  }).join("");
}

function renderRules(rules) {
  const rows = rules.map(r => `<tr>
    <td><code>${esc(r.id)}</code><div class="note">${esc(r.notes)}</div></td>
    <td>${r.enabled ? `<span class="pill ${r.severity.toLowerCase()}">${esc(r.severity)}</span>`
                    : `<span class="pill basis">disabled</span>`}</td>
    <td>${esc(r.basis.replace("_"," "))}</td>
    <td class="muted">${esc(r.zone_class || "—")}</td>
    <td class="muted">${esc(r.persistence_s)}s</td>
  </tr>`).join("");
  return `<table><thead><tr><th>Rule</th><th>Sev</th><th>Basis</th><th>Zone class</th><th>Confirm</th></tr></thead>
    <tbody>${rows}</tbody></table>`;
}

function renderFindings(findings) {
  if (!findings.length) return `<div class="empty">Configuration audit: no findings.</div>`;
  return `<table><thead><tr><th>Level</th><th>Subject</th><th>Finding</th></tr></thead><tbody>
    ${findings.map(f => `<tr><td><span class="pill ${f.level === "error" ? "p1" : f.level === "warning" ? "p2" : "basis"}">${esc(f.level)}</span></td>
      <td><code>${esc(f.subject)}</code></td><td class="muted">${esc(f.message)}</td></tr>`).join("")}
  </tbody></table>`;
}

function render() {
  const d = DATA;
  document.getElementById("site-name").textContent = d.site.name;
  document.getElementById("site-sub").textContent =
    `${d.scenario.name} · ${d.scenario.duration_label} of simulated time · ${d.scenario.camera_count} cameras · ${d.scenario.frames.toLocaleString()} analysis ticks`;
  document.getElementById("scenario-desc").textContent = d.scenario.description;

  document.getElementById("kpis").innerHTML = [
    ["Open alerts", d.kpis.alerts],
    ["P1 · immediate danger", d.kpis.p1],
    ["Escalated (nobody acknowledged)", d.kpis.escalated],
    ["Observations declined", d.kpis.declined.toLocaleString()],
    ["Mean confirmation", d.kpis.mean_confirm_s + "s"],
    ["Worst camera coverage", d.kpis.coverage_min == null ? "n/a" : Math.round(d.kpis.coverage_min * 100) + "%"],
  ].map(([l, v]) => `<div class="kpi"><div class="v">${esc(v)}</div><div class="l">${esc(l)}</div></div>`).join("");

  document.getElementById("events").innerHTML =
    d.events.length ? d.events.map(renderEvent).join("") : `<div class="empty">No alerts. That is the correct output for this scenario.</div>`;
  document.getElementById("declined").innerHTML = renderDeclined(d.declined);
  document.getElementById("coverage").innerHTML = renderCoverage(d.coverage);
  document.getElementById("rules").innerHTML = renderRules(d.rules);
  document.getElementById("findings").innerHTML = renderFindings(d.findings);
}

document.addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-act]");
  if (!btn) return;
  const id = btn.dataset.id;
  const act = btn.dataset.act;
  const ev = DATA.events.find(x => x.event_id === id);
  if (!ev) return;
  if (ev.status === "closed" || ev.status === "dismissed") return;
  const now = "now";
  if (act === "ack") { ev.status = "acknowledged"; ev.audit.push({at: now, actor: "you", action: "acknowledged", detail: ""}); }
  if (act === "action") { ev.status = "actioned"; ev.audit.push({at: now, actor: "you", action: "action_taken", detail: "corrective action recorded"}); }
  if (act === "close") { ev.status = "closed"; ev.audit.push({at: now, actor: "you", action: "closed", detail: ""}); }
  if (act === "dismiss") {
    const sel = document.querySelector(`select[data-role="reason"][data-id="${CSS.escape ? CSS.escape(id) : id}"]`);
    if (!sel || !sel.value) { alert("A dismissal needs a reason code — that code is the training signal."); return; }
    ev.status = "dismissed"; ev.dismiss_reason = sel.value;
    ev.audit.push({at: now, actor: "you", action: "dismissed", detail: sel.value});
  }
  render();
});

render();
"""

HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Obsidian Surveillance — operator board (synthetic scenario)</title>
<style>__CSS__</style>
</head>
<body>
  <h1 id="site-name">…</h1>
  <p class="sub" id="site-sub"></p>
  <p class="sub" id="scenario-desc" style="max-width:80ch"></p>

  <div class="banner">
    <b>Synthetic scenario.</b> No footage is used. Frames are generated by
    <code>engine/scenarios.py</code> and processed by the real rule engine
    (<code>engine/</code>): the three-valued logic, persistence windows, dedupe, cooldown,
    geometry abstention and escalation in this board are the shipped implementation, not a mock-up.
    Dispositions you make here are client-side only and are not persisted.
  </div>

  <div class="kpis" id="kpis"></div>

  <div class="grid">
    <div>
      <h2>Alert queue — with evidence and disposition</h2>
      <div id="events"></div>
    </div>
    <div>
      <h2>What the system declined to alert on</h2>
      <p class="sub" style="margin-bottom:10px">
        Unobservable situations are recorded as <code>unknown</code>, never as violations. This list
        is the reason the alert queue above is short enough to be read.
      </p>
      <div class="card" style="padding:0; overflow:hidden" id="declined"></div>

      <h2>Camera coverage</h2>
      <p class="sub" style="margin-bottom:10px">
        The fraction of person-observations that could be decided at all. A camera below the
        60% gate is a coverage gap to fix, not a compliance success.
      </p>
      <div id="coverage"></div>
    </div>
  </div>

  <h2>Rules in force</h2>
  <div class="card" style="padding:0; overflow:hidden" id="rules"></div>

  <h2>Configuration audit</h2>
  <div class="card" style="padding:0; overflow:hidden" id="findings"></div>

  <footer>
    Obsidian Surveillance · Phase 0 reference implementation ·
    regenerate with <code>python3 tools/build_demo.py</code> ·
    design documents in <code>docs/</code>
  </footer>

<script>window.__DATA__ = __PAYLOAD__;</script>
<script>__JS__</script>
</body>
</html>
"""


def build(scenario_name: str) -> tuple[str, dict]:
    rules = load_rules(os.path.join(ROOT, "config", "rules", "mvp.yaml"))
    site = load_site(os.path.join(ROOT, "config", "site", "example-site.yaml"))
    scenario = SCENARIOS[scenario_name]()
    engine = Engine(rules, site.registry)
    result = run_frames(engine, scenario.frames)
    payload = build_payload(scenario, result, rules, site)

    html = (
        HTML.replace("__CSS__", CSS)
        .replace("__PAYLOAD__", json.dumps(payload, indent=None, allow_nan=False))
        .replace("__JS__", JS)
    )
    return html, payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the operator-board demo")
    parser.add_argument("--scenario", default="riverside-morning", choices=sorted(SCENARIOS))
    parser.add_argument("--out", default=os.path.join(ROOT, "demo", "index.html"))
    args = parser.parse_args()

    html, payload = build(args.scenario)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(html)

    print(f"wrote {args.out}")
    print(
        f"  {payload['kpis']['alerts']} alerts, {payload['kpis']['p1']} P1, "
        f"{payload['kpis']['declined']} declined observations, "
        f"{payload['scenario']['frames']} ticks"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
