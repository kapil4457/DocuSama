"""Report store: JSON results + HTML report + baseline pin + regression gate."""

from __future__ import annotations

import html
import json
import time
from pathlib import Path

from config import get_eval_config

CONF = get_eval_config()


def write_report(reports_dir: Path, suite: str, report: dict, run_id: str | None = None) -> Path:
    """One suite's bundle. `run_id` places the suite under a shared
    invocation directory (reports/<run_id>/<suite>/) so a multi-suite
    invocation lands in one place; without it a fresh timestamp is used."""
    run_dir = reports_dir / (run_id or time.strftime("%Y-%m-%dT%H-%M-%S")) / suite
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "results.json").write_text(json.dumps(report, indent=2, default=str))
    (run_dir / "summary.json").write_text(json.dumps(report["summary"], indent=2, default=str))
    (run_dir / "report.html").write_text(render_html(report))
    return run_dir


_STATUS_COLORS = {"pass": "var(--pass)", "fail": "var(--fail)",
                  "error": "var(--warn)", "incomplete": "var(--warn)",
                  "skipped": "var(--muted)"}


def render_html(report: dict) -> str:
    s = report["summary"]
    # Metric details embed model answer text and error strings — escape
    # everything interpolated into the report (answer text is untrusted).
    esc = lambda v: html.escape(str(v), quote=False)
    rows = []
    for r in report["results"][:50]:
        color = _STATUS_COLORS.get(r["status"], "var(--muted)")
        fails = [f"{x['metric']}: {x['detail']}" for x in r.get("scores", []) if x.get("pass") is False]
        rows.append(f"<tr><td>{esc(r.get('id', '?'))}</td><td style='color:{color};font-weight:600'>{esc(r['status'])}</td>"
                    f"<td>{esc(r.get('failure_type') or '—')}</td><td>{esc('; '.join(fails) or '—')}</td></tr>")
    metrics = "".join(
        f"<div class='tile'><b>{esc(m)}</b><span>{v['mean']:.2f}</span><small>n={v['n']}</small></div>"
        for m, v in s.get("metrics", {}).items())
    failure_rows = "".join(f"<li><b>{esc(k)}</b> × {v}</li>" for k, v in s.get("failure_types", {}).items()) or "<li>none</li>"
    cost = s.get("cost", {})
    pass_rate = s.get("pass_rate", 0.0)
    rate_color = "var(--pass)" if pass_rate >= 0.95 else ("var(--warn)" if pass_rate >= 0.5 else "var(--fail)")
    meta = report.get("run_meta", {})
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{esc(report['suite'])} report</title>
<style>
:root {{ --pass: #16a34a; --fail: #dc2626; --warn: #d97706; --muted: #6b7280; }}
body {{ font-family: system-ui, sans-serif; margin: 2rem; background: #f7f8fa; color: #1a1d23; }}
h1 {{ font-size: 1.5rem; }} h2 {{ font-size: 1.1rem; margin-top: 1.6rem; }}
.grid {{ display: flex; gap: 1rem; flex-wrap: wrap; margin: 1rem 0; }}
.tile {{ background: white; border: 1px solid #e2e6ec; border-radius: 10px; padding: .8rem 1.2rem; min-width: 120px; }}
.tile b {{ display: block; color: #5b6472; font-size: .75rem; text-transform: uppercase; letter-spacing: .08em; }}
.tile span {{ font-size: 1.6rem; font-weight: 700; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
td, th {{ border-bottom: 1px solid #e2e6ec; padding: .5rem; text-align: left; }}
.meta {{ color: #5b6472; font-size: .85rem; }}
</style></head><body>
<h1>{esc(report['suite'])} — {esc(report['mode'])}</h1>
<p class="meta">{esc(meta.get('started_at', ''))} · dataset {esc(meta.get('dataset_version', '?'))} · commit {esc(meta.get('commit_sha', '?'))} · cost {esc(cost)}</p>
<div class="grid">
  <div class="tile"><b>cases</b><span>{s.get('cases', 0)}</span></div>
  <div class="tile"><b>pass</b><span style="color:var(--pass)">{s.get('pass', 0)}</span></div>
  <div class="tile"><b>fail</b><span style="color:var(--fail)">{s.get('fail', 0)}</span></div>
  <div class="tile"><b>error</b><span style="color:var(--warn)">{s.get('error', 0)}</span></div>
  <div class="tile"><b>incomplete</b><span style="color:var(--warn)">{s.get('incomplete', 0)}</span></div>
  <div class="tile"><b>skipped</b><span style="color:var(--muted)">{s.get('skipped', 0)}</span></div>
  <div class="tile"><b>pass rate</b><span style="color:{rate_color}">{pass_rate:.0%}</span></div>
  <div class="tile"><b>avg latency</b><span>{s.get('latency_ms_avg', 0) / 1000:.1f}s</span></div>
</div>
<h2>Metric aggregates</h2><div class="grid">{metrics}</div>
<h2>Failure breakdown</h2><ul>{failure_rows}</ul>
<h2>Cases (first 50)</h2>
<table><tr><th>case</th><th>status</th><th>type</th><th>failures</th></tr>{''.join(rows)}</table>
</body></html>"""


def write_run_index(reports_dir: Path, run_id: str, run_report: dict) -> Path:
    """Consolidated invocation-level report: run_summary.json + index.html in
    reports/<run_id>/, linking every suite bundle that landed under the same
    run_id. `run_report.suites` entries: {suite, mode, summary, report} where
    `report` is the suite bundle's path relative to the run directory."""
    run_dir = reports_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    suites = run_report.get("suites", [])
    totals = {"cases": 0, "pass": 0, "fail": 0, "error": 0,
              "incomplete": 0, "skipped": 0}
    failure_types: dict[str, int] = {}
    cost_usd = 0.0
    for entry in suites:
        s = entry.get("summary") or {}
        for key in totals:
            totals[key] += int(s.get(key, 0) or 0)
        for k, v in (s.get("failure_types") or {}).items():
            failure_types[k] = failure_types.get(k, 0) + int(v)
        cost_usd += float((s.get("cost") or {}).get("estimated_usd", 0.0))
    evaluated = totals["cases"] - totals["skipped"] - totals["incomplete"]
    totals["pass_rate"] = totals["pass"] / evaluated if evaluated else 0.0
    totals["estimated_usd"] = round(cost_usd, 4)
    run_report = {**run_report, "totals": totals, "failure_types": failure_types}

    (run_dir / "run_summary.json").write_text(json.dumps(run_report, indent=2, default=str))

    esc = lambda v: html.escape(str(v), quote=False)
    rows = []
    for entry in suites:
        s = entry.get("summary") or {}
        pr = float(s.get("pass_rate", 0.0))
        color = "var(--pass)" if pr >= 0.95 else ("var(--warn)" if pr >= 0.5 else "var(--fail)")
        link = (f"<a href='{esc(entry['report'])}'>{esc(entry['suite'])}</a>"
                if entry.get("report") else esc(entry["suite"]))
        rows.append(
            f"<tr><td>{link}</td><td>{esc(entry.get('mode', '?'))}</td>"
            f"<td>{int(s.get('cases', 0))}</td>"
            f"<td style='color:var(--pass)'>{int(s.get('pass', 0))}</td>"
            f"<td style='color:var(--fail)'>{int(s.get('fail', 0))}</td>"
            f"<td style='color:var(--warn)'>{int(s.get('error', 0))}</td>"
            f"<td style='color:var(--warn)'>{int(s.get('incomplete', 0))}</td>"
            f"<td style='color:var(--muted)'>{int(s.get('skipped', 0))}</td>"
            f"<td style='color:{color};font-weight:600'>{pr:.0%}</td></tr>")
    violations = run_report.get("violations") or []
    viol_html = "".join(f"<li>{esc(v)}</li>" for v in violations) or "<li>none</li>"
    outcome = run_report.get("outcome", "done")
    outcome_color = {"gate passed": "var(--pass)", "done": "var(--pass)",
                     "gate failed": "var(--fail)"}.get(outcome, "var(--fail)")
    (run_dir / "index.html").write_text(f"""<!doctype html><html><head><meta charset="utf-8">
<title>DocuSama eval run {esc(run_id)}</title>
<style>
:root {{ --pass: #16a34a; --fail: #dc2626; --warn: #d97706; --muted: #6b7280; }}
body {{ font-family: system-ui, sans-serif; margin: 2rem; background: #f7f8fa; color: #1a1d23; }}
h1 {{ font-size: 1.5rem; }} h2 {{ font-size: 1.1rem; margin-top: 1.6rem; }}
.grid {{ display: flex; gap: 1rem; flex-wrap: wrap; margin: 1rem 0; }}
.tile {{ background: white; border: 1px solid #e2e6ec; border-radius: 10px; padding: .8rem 1.2rem; min-width: 120px; }}
.tile b {{ display: block; color: #5b6472; font-size: .75rem; text-transform: uppercase; letter-spacing: .08em; }}
.tile span {{ font-size: 1.6rem; font-weight: 700; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
td, th {{ border-bottom: 1px solid #e2e6ec; padding: .5rem; text-align: left; }}
.meta {{ color: #5b6472; font-size: .85rem; }}
</style></head><body>
<h1>DocuSama evaluation run — {esc(run_id)}</h1>
<p class="meta">{esc(run_report.get('started_at', ''))} · commit {esc(run_report.get('commit_sha', '?'))} ·
dataset {esc(run_report.get('dataset_version', '?'))} · {esc(run_report.get('invocation', ''))}</p>
<div class="grid">
  <div class="tile"><b>suites</b><span>{len(suites)}</span></div>
  <div class="tile"><b>cases</b><span>{totals['cases']}</span></div>
  <div class="tile"><b>pass</b><span style="color:var(--pass)">{totals['pass']}</span></div>
  <div class="tile"><b>fail</b><span style="color:var(--fail)">{totals['fail']}</span></div>
  <div class="tile"><b>error</b><span style="color:var(--warn)">{totals['error']}</span></div>
  <div class="tile"><b>incomplete</b><span style="color:var(--warn)">{totals['incomplete']}</span></div>
  <div class="tile"><b>skipped</b><span style="color:var(--muted)">{totals['skipped']}</span></div>
  <div class="tile"><b>pass rate</b><span>{totals['pass_rate']:.0%}</span></div>
  <div class="tile"><b>est. cost</b><span>${totals['estimated_usd']:.2f}</span></div>
  <div class="tile"><b>outcome</b><span style="color:{outcome_color}">{esc(outcome)}</span></div>
</div>
<h2>Suites</h2>
<table><tr><th>suite</th><th>mode</th><th>cases</th><th>pass</th><th>fail</th>
<th>error</th><th>incomplete</th><th>skipped</th><th>pass rate</th></tr>
{''.join(rows)}</table>
<h2>Failure types across suites</h2>
<ul>{''.join(f"<li><b>{esc(k)}</b> × {v}</li>" for k, v in failure_types.items()) or "<li>none</li>"}</ul>
<h2>Gate / strict violations</h2><ul>{viol_html}</ul>
</body></html>""")
    return run_dir


def _baseline_entry_path(suite: str, mode: str) -> str:
    # Mock and live scores are fundamentally different populations (scripted
    # responses vs real model decisions) — they are stored and gated separately.
    return f"{suite}.{mode}"


def pin_baseline(suite: str, report: dict) -> Path:
    path = CONF.reports_dir / "baseline.json"
    baseline = json.loads(path.read_text()) if path.exists() else {}
    mode = report.get("mode", "live")
    # Legacy flat baselines (pre mode-separation) are live-baseline artifacts.
    if suite in baseline and isinstance(baseline[suite], dict) and "pass_rate" in baseline[suite]:
        baseline[f"{suite}.live"] = baseline.pop(suite)
    baseline[_baseline_entry_path(suite, mode)] = {
        "pass_rate": report["summary"]["pass_rate"],
        "metrics": {m: v["mean"] for m, v in report["summary"].get("metrics", {}).items()},
        "pinned_at": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dataset_version": (report.get("run_meta") or {}).get("dataset_version"),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(baseline, indent=2))
    return path


def check_gate(suite: str, report: dict, tolerance: float = 0.05) -> list[str]:
    """Returns a list of violations (empty = gate passes). Only meaningful
    against a pinned baseline from a reviewed run, of the SAME mode (mock and
    live baselines are separate) and the SAME dataset version — a changed
    corpus silently shifts every metric, so a mismatch is itself a violation."""
    path = CONF.reports_dir / "baseline.json"
    if not path.exists():
        return [f"no baseline pinned for gate ({path}) - run `evaluation pin <suite>` first"]
    mode = report.get("mode", "live")
    store = json.loads(path.read_text())
    baseline = store.get(_baseline_entry_path(suite, mode)) or store.get(suite)
    if isinstance(baseline, dict) and "pass_rate" not in baseline:
        baseline = None
    if not baseline:
        return [f"no {mode} baseline for suite {suite}"]
    violations = []
    # Incomplete cases are not evidence either way — a gate must not pass on
    # a report where required metrics were never evaluated.
    if (report["summary"].get("incomplete") or 0) > 0:
        violations.append(
            f"{report['summary']['incomplete']} incomplete case(s) - required metrics were "
            "never evaluated; fix coverage before gating")
    current_dv = (report.get("run_meta") or {}).get("dataset_version")
    if baseline.get("dataset_version") and current_dv and current_dv != baseline["dataset_version"]:
        violations.append(
            f"dataset_version changed since baseline: {baseline['dataset_version'][:12]} -> "
            f"{current_dv[:12]} - re-pin the baseline before gating")
    pr = report["summary"]["pass_rate"]
    if pr < baseline["pass_rate"] - tolerance:
        violations.append(f"pass_rate {pr:.2f} < baseline {baseline['pass_rate']:.2f} - {tolerance}")
    for m, mean in report["summary"].get("metrics", {}).items():
        base = baseline.get("metrics", {}).get(m)
        if base is not None and mean < base - tolerance:
            violations.append(f"metric {m} {mean:.2f} < baseline {base:.2f} - {tolerance}")
    return violations
