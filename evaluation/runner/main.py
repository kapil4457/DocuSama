"""Evaluation CLI.

  python -m runner.main run <suite|all> [--mode live|mock] [--limit N] [--gate]
  python -m runner.main pin <suite>                 # pin baseline from the LATEST report
  python -m runner.main shadow [--hours 24]         # score recent production turns
  python -m runner.main cleanup                     # eval-org DB inventory + purge script
  python -m runner.main mcp-setup | mcp-disable

Every invocation shares ONE run id: all suites of a `run all` land under the
same reports/<run-id>/ directory, and a consolidated index.html +
run_summary.json is written there at the end of the run.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from config import get_eval_config

CONF = get_eval_config()


def _latest_report(suite: str) -> dict | None:
    reports = sorted(CONF.reports_dir.glob(f"*/{suite}/summary.json"))
    if not reports:
        return None
    run_dir = reports[-1].parent
    return json.loads((run_dir / "results.json").read_text())


def _print_run_summary(run_id: str, suite_entries: list[dict], outcome: str) -> None:
    """Console recap of the whole invocation (details live in index.html)."""
    print("\n================ EVALUATION RUN SUMMARY ================")
    header = f"{'suite':22} {'mode':6} {'cases':>5} {'pass':>5} {'fail':>5} " \
             f"{'err':>4} {'inc':>4} {'skip':>4} {'rate':>6}"
    print(header)
    totals = {"cases": 0, "pass": 0, "fail": 0, "error": 0,
              "incomplete": 0, "skipped": 0}
    for e in suite_entries:
        s = e.get("summary") or {}
        for key in totals:
            totals[key] += int(s.get(key, 0) or 0)
        rate = float(s.get("pass_rate", 0.0) or 0.0)
        print(f"{e['suite'][:22]:22} {e.get('mode', '?')[:6]:6} "
              f"{int(s.get('cases', 0)):>5} {int(s.get('pass', 0)):>5} "
              f"{int(s.get('fail', 0)):>5} {int(s.get('error', 0)):>4} "
              f"{int(s.get('incomplete', 0)):>4} {int(s.get('skipped', 0)):>4} "
              f"{rate:>6.0%}")
    evaluated = totals["cases"] - totals["skipped"] - totals["incomplete"]
    rate = totals["pass"] / evaluated if evaluated else 0.0
    print("-" * len(header))
    print(f"total: {totals['cases']} cases, {totals['pass']} pass, "
          f"{totals['fail']} fail, {totals['error']} errors, "
          f"{totals['incomplete']} incomplete, {totals['skipped']} skipped "
          f"| pass rate {rate:.0%}")
    print(f"report: reports/{run_id}/index.html")
    print(f"outcome: {outcome}")


def main():
    parser = argparse.ArgumentParser(prog="evaluation")
    parser.add_argument("command", choices=["run", "pin", "shadow", "cleanup",
                                           "mcp-setup", "mcp-disable"])
    parser.add_argument("target", nargs="?", default="all")
    parser.add_argument("--mode", default=None, choices=["live", "mock", "shadow"])
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--only", nargs="*", default=None)
    parser.add_argument("--gate", action="store_true")
    parser.add_argument("--strict", action="store_true",
                        help="fail unless every case passes with no skips or incomplete metrics")
    parser.add_argument("--fail-on-errors", action="store_true",
                        help="exit nonzero if any case ends with status=error")
    parser.add_argument("--hours", type=float, default=24.0)
    parser.add_argument("--tolerance", type=float, default=0.05)

    args = parser.parse_args()

    from runner.engine import run_suite, run_shadow, _RunBudget
    from runner.reports import check_gate, pin_baseline, write_run_index
    import runner.suites as suites_mod

    if args.command == "shadow":
        run_id = time.strftime("%Y-%m-%dT%H-%M-%S")
        report = run_shadow(since_hours=args.hours, limit=500, run_id=run_id)
        print(json.dumps(report["summary"], indent=2, default=str))
        print(f"report: reports/{run_id}/shadow/")
        return

    if args.command == "pin":
        report = _latest_report(args.target)
        if not report:
            print(f"no report found for {args.target} - run it first")
            sys.exit(1)
        path = pin_baseline(args.target, report)
        print(f"baseline pinned for {args.target}: {path}")
        return

    if args.command == "cleanup":
        from runner.cleanup import main as cleanup_main
        sys.exit(cleanup_main())

    if args.command in ("mcp-setup", "mcp-disable"):
        from runner.mcp_setup import main as mcp_main
        sys.argv = [sys.argv[0]] + (["--disable"] if args.command == "mcp-disable" else [])
        mcp_main()
        return

    suites = list(suites_mod.SUITES.keys()) if args.target == "all" else [args.target]
    if args.target != "all" and args.target not in suites_mod.SUITES:
        print(f"error: unknown suite {args.target!r}; available: {sorted(suites_mod.SUITES)}")
        sys.exit(2)
    # Gate semantics: `--gate` is the zero-cost PR gate — mock mode unless a
    # mode was given explicitly. Shadow runs via its own command only.
    if args.mode == "shadow":
        print("error: `run` does not accept --mode shadow; use `evaluation shadow`")
        sys.exit(2)
    mode = args.mode or ("mock" if args.gate else None)

    # One run id (and one cost budget) for the whole invocation: every suite
    # of a `run all` lands under the same reports/<run-id>/ directory and
    # shares the ceiling across suites so the limit is a run ceiling.
    run_id = time.strftime("%Y-%m-%dT%H-%M-%S")
    budget = _RunBudget()

    all_violations = []
    case_errors = 0
    strict_failures = []
    suite_entries = []
    for suite in suites:
        print(f"=== {suite} ===", flush=True)
        report = run_suite(suite, mode=mode or "live", limit=args.limit, only_ids=args.only,
                           budget=budget, run_id=run_id)
        summary = report.get("summary", {})
        case_errors += int(summary.get("error", 0) or 0)
        if args.strict:
            cases = int(summary.get("cases", 0) or 0)
            passed = int(summary.get("pass", 0) or 0)
            failures = {
                key: int(summary.get(key, 0) or 0)
                for key in ("fail", "error", "incomplete", "skipped")
            }
            if cases <= 0 or passed != cases or any(failures.values()):
                strict_failures.append((suite, cases, passed, failures))
        print(f"  cases={summary.get('cases', 0)} pass={summary.get('pass', 0)} "
              f"fail={summary.get('fail', 0)} error={summary.get('error', 0)} "
              f"incomplete={summary.get('incomplete', 0)} "
              f"pass_rate={summary.get('pass_rate', 0):.0%}", flush=True)
        for result in report.get("results", []):
            if result.get("status") == "error":
                print(f"  ERROR {result.get('id', '<unknown>')}: "
                      f"{result.get('detail') or 'no details'}", flush=True)
        if summary.get("failure_types"):
            print(f"  failure types: {summary['failure_types']}", flush=True)
        if summary.get("cost"):
            print(f"  cost: {summary['cost']}", flush=True)
        skipped = [s.get("detail") for s in
                   [x for r in report.get("results", []) for x in r.get("scores", [])]
                   if s.get("failure_type") == "skipped"]
        for s in set(skipped):
            print(f"  skipped: {s[:120]}")
        if args.gate:
            violations = check_gate(suite, report, tolerance=args.tolerance)
            for v in violations:
                print(f"  GATE VIOLATION: {v}")
            all_violations.extend(violations)
        # Suites that produced files on disk (run_meta present ⇒ the report
        # pipeline ran) are linkable from the run index; preflight-skip
        # shapes never wrote a bundle.
        suite_entries.append({
            "suite": suite,
            "mode": report.get("mode", mode or "live"),
            "summary": summary,
            "report": f"{suite}/report.html" if report.get("run_meta") else None,
        })

    outcome = "done"
    if all_violations:
        outcome = "gate failed"
    elif strict_failures:
        outcome = "strict failed"
    elif args.fail_on_errors and case_errors:
        outcome = "errors"

    run_report = {
        "run_id": run_id,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "invocation": (f"run {args.target} --mode {mode or 'live'}"
                       + (" --gate" if args.gate else "")
                       + (" --strict" if args.strict else "")),
        "suites": suite_entries,
        "violations": all_violations,
        "outcome": outcome,
    }
    try:
        from runner.engine import _git_sha, _doc_dataset_version
        run_report["commit_sha"] = _git_sha()
        run_report["dataset_version"] = _doc_dataset_version()
    except Exception:
        pass
    write_run_index(CONF.reports_dir, run_id, run_report)
    _print_run_summary(run_id, suite_entries, outcome)

    if all_violations:
        print(f"\nGATE FAILED: {len(all_violations)} violation(s)")
        sys.exit(1)
    if strict_failures:
        for suite, cases, passed, failures in strict_failures:
            print(f"  STRICT FAILURE {suite}: cases={cases}, pass={passed}, "
                  f"non-pass={failures}")
        print(f"\nSTRICT RUN FAILED: {len(strict_failures)} suite(s) were not fully passing")
        sys.exit(1)
    if args.fail_on_errors and case_errors:
        print(f"\nRUN FAILED: {case_errors} case(s) ended with errors")
        sys.exit(1)
    print("\ngate passed" if args.gate else "\ndone")


if __name__ == "__main__":
    main()
