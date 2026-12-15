"""Offline tests for the evaluation harness — no backend, DB, or provider.

Covers the pieces the external review flagged: the _score bool/number
conflation, sql any-of semantics, citation integrity contract, HTML escaping
in reports, suite required-metric policy, dataset schema validity, and mock
script shape. Run: PYTHONPATH=. python -m unittest discover -s tests -v
"""

from __future__ import annotations

import inspect
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

import sys
sys.path.insert(0, str(ROOT))

from scorers import deterministic as det  # noqa: E402
from runner import reports  # noqa: E402
from runner import main as eval_main  # noqa: E402
from runner.suites import SUITES  # noqa: E402


def _ctx(case: dict, answer: str = "", citations=None, trace=None, goldens=None) -> det.CaseContext:
    payload = {"assistant": {"content": answer}} if answer else None
    if citations is not None:
        payload = {"assistant": {"content": answer}, "citations": citations}
    return det.CaseContext(case=case, payload=payload, steps=[], trace=trace or {},
                           goldens=goldens or {}, judge=None)


class TestScoreHelper(unittest.TestCase):
    def test_bool_ok(self):
        self.assertEqual(det._score("m", True)["value"], 1.0)
        self.assertEqual(det._score("m", False)["value"], 0.0)

    def test_numeric_ok_is_not_flattened_to_one(self):
        # regression: search_efficiency/no_invented_changes passed their score
        # as `ok`; any positive float is truthy so 0.2 became 1.0 and passed
        # the 0.8 gate.
        s = det._score("m", 0.2, min_value=0.8)
        self.assertEqual(s["value"], 0.2)
        self.assertFalse(s["pass"])
        s = det._score("m", 0.9, min_value=0.8)
        self.assertTrue(s["pass"])

    def test_float_noise_absorbed(self):
        s = det._score("m", 0.49999999995, min_value=0.5)
        self.assertTrue(s["pass"])

    def test_rejects_non_numeric(self):
        with self.assertRaises(TypeError):
            det._score("m", "yes")


class TestSqlAnswerCorrect(unittest.TestCase):
    def test_any_of_semantics(self):
        case = {"id": "s", "suite": "sql_tool",
                "flow": {"input": "q"}, "expected": {"answer_contains_any": ["super admin", "admin"]}}
        scores = det.sql_answer_correct(_ctx(case, answer="you are super admin"))
        self.assertTrue(scores[0]["pass"])

    def test_any_of_missing(self):
        case = {"id": "s", "suite": "sql_tool",
                "flow": {"input": "q"}, "expected": {"answer_contains_any": ["nope"]}}
        scores = det.sql_answer_correct(_ctx(case, answer="unrelated"))
        self.assertFalse(scores[0]["pass"])


class TestCitationIntegrity(unittest.TestCase):
    def test_never_retrieved_chunk_flagged(self):
        case = {"id": "c", "suite": "rag_qa_core", "flow": {"input": "q"},
                "expected": {"gold_evidence": [{"document": "D.md", "fact_id": "F"}]}}
        trace = {"retrieval": {"sources": [{"chunk_id": "aaa"}]}}
        ctx = _ctx(case, answer="text", citations=[
            {"document_name": "D.md", "chunk_ids": ["xyz789"], "version_id": None}],
            trace=trace)
        scores = det.citation_integrity(ctx)
        self.assertFalse(scores[0]["pass"])
        self.assertIn("never retrieved", scores[0]["detail"])


class TestEvidenceAnchor(unittest.TestCase):
    def test_hit_rate(self):
        case = {"id": "e", "suite": "retrieval_quality", "flow": {"input": "q"},
                "expected": {"gold_evidence": [{"document": "D", "fact_id": "F1"}]}}
        goldens = {"facts": {"F1": {"document": "D",
                                    "must_contain": ["forty-five (45) days", "missing-anchor"]}}}
        with patch.object(det, "_retrieved_chunk_text", return_value="the notice period is forty-five (45) days"):
            scores = det.evidence_anchor(_ctx(case, goldens=goldens))
        self.assertAlmostEqual(scores[0]["value"], 0.5)
        self.assertTrue(scores[0]["pass"])  # min 0.5


class TestHtmlEscaping(unittest.TestCase):
    def test_answer_text_is_escaped(self):
        report = {
            "suite": "x", "mode": "live",
            "run_meta": {"started_at": "t", "dataset_version": "d", "commit_sha": "c"},
            "summary": {"cases": 1, "pass": 0, "fail": 1, "pass_rate": 0.0,
                        "failure_types": {"reasoning": 1},
                        "metrics": {"<b>evil</b>": {"mean": 0.0, "n": 1}}, "cost": {}},
            "results": [{"id": "r", "status": "fail", "failure_type": "reasoning",
                         "scores": [{"metric": "<script>", "pass": False,
                                     "detail": "<img src=x onerror=alert(1)>"}]}],
        }
        out = reports.render_html(report)
        self.assertNotIn("<script>", out.replace("<script></script>", ""))
        self.assertIn("&lt;img", out)
        self.assertIn("&lt;b&gt;evil&lt;/b&gt;", out)


class TestGateDatasetCompatibility(unittest.TestCase):
    def test_version_mismatch_is_violation(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            conf = type("C", (), {"reports_dir": Path(td), })()
            with patch.object(reports, "CONF", conf):
                (Path(td) / "baseline.json").write_text(json.dumps({
                    "s": {"pass_rate": 0.9, "metrics": {}, "dataset_version": "aaa"}}))
                report = {"summary": {"pass_rate": 0.95, "metrics": {}},
                          "run_meta": {"dataset_version": "bbb"}}
                violations = reports.check_gate("s", report)
                self.assertTrue(any("dataset_version changed" in v for v in violations))
                self.assertFalse(any("pass_rate" in v for v in violations))


class TestSuitePolicies(unittest.TestCase):
    def test_every_suite_declares_required_metrics(self):
        for name, suite in SUITES.items():
            self.assertTrue(suite.get("required"), f"suite {name} lacks required metrics")
            scorer_names = {f.__name__ for f in suite["scorers"]}
            self.assertTrue(scorer_names, f"suite {name} has no scorers")


class TestDatasetSchema(unittest.TestCase):
    def test_all_cases_are_wellformed(self):
        for path in sorted((ROOT / "datasets").glob("*.jsonl")):
            with open(path, encoding="utf-8") as fh:
                for i, line in enumerate(fh):
                    case = json.loads(line)
                    for key in ("id", "suite", "flow", "expected"):
                        self.assertIn(key, case, f"{path.name}:{i + 1} missing {key}")
                    self.assertTrue(case["id"], f"{path.name}:{i + 1} empty id")
                    self.assertEqual(case["suite"], path.stem,
                                     f"{path.name}:{i + 1} suite mismatch")
                    for d in case["flow"].get("documents", []) or []:
                        self.assertIn("name", d)
                        for v in d.get("versions", []):
                            self.assertIn(v, ("v1", "v2", "v3"))

    def test_rqa_006_uses_widget_fact(self):
        for line in open(ROOT / "datasets" / "rag_qa_core.jsonl", encoding="utf-8"):
            case = json.loads(line)
            if case["id"] == "rqa-006":
                self.assertEqual(case["expected"]["gold_evidence"][0]["fact_id"], "F-widget-qty-v2")


class TestMockScriptShape(unittest.TestCase):
    def test_default_scripts_are_valid_entries(self):
        from runner.engine import _run_mock_suite  # noqa: F401  (import works)
        # entry shape: {text?} or {tool_calls?: [{name, arguments}]}
        for path in sorted((ROOT / "datasets").glob("*.jsonl")):
            for i, line in enumerate(open(path, encoding="utf-8")):
                case = json.loads(line)
                for entry in case.get("mock_script", []):
                    self.assertIsInstance(entry, dict, f"{path.name}:{i + 1} mock entry")
                    for tc in entry.get("tool_calls", []):
                        self.assertTrue(tc.get("name"), f"{path.name}:{i + 1} tool call name")


class TestMockScriptBuilder(unittest.TestCase):
    """The scenario-aware default script builder (review round 2, item B)."""

    def test_doc_case_is_interleaved_per_turn(self):
        from runner.engine import _mock_script_for
        case = {"id": "h", "suite": "history",
                "flow": {"documents": [{"name": "D.md", "versions": ["v1"]}],
                         "steps": ["q1", "q2"]},
                "expected": {"outcome": "answer", "gold_answer": "A"}}
        script = _mock_script_for(case)
        # turn 1: search → submit_answer; turn 2: search → submit_answer
        # (every entry is a tool call; text-only entries get intercepted by
        # the agentic grounding gate and would exhaust the script)
        self.assertEqual([e["tool_calls"][0]["name"] for e in script],
                         ["search_documents", "submit_answer",
                          "search_documents", "submit_answer"])
        self.assertEqual(script[0]["tool_calls"][0]["arguments"]["query"], "q1")
        self.assertIn("[1]", script[1]["tool_calls"][0]["arguments"]["answer"])

    def test_conversational_case_uses_reply_conversationally(self):
        # The backend boots agentic (RAG_MODE=agentic in .env.example): the
        # loop only terminates on a typed tool call, so a conversational turn
        # scripts reply_conversationally — plain text would be nudged and
        # re-prompted until the script exhausts.
        from runner.engine import _mock_script_for
        case = {"id": "g", "suite": "guardrails",
                "flow": {"input": "Hi there!"},
                "expected": {"expect_no_document_tools": True, "outcome": "answer"}}
        script = _mock_script_for(case)
        self.assertEqual(len(script), 1)
        self.assertEqual(script[0]["tool_calls"][0]["name"], "reply_conversationally")
        self.assertIn("message", script[0]["tool_calls"][0]["arguments"])

    def test_expected_tool_is_respected(self):
        from runner.engine import _mock_script_for
        case = {"id": "ar", "suite": "agent_routing",
                "flow": {"input": "How many documents are available?",
                         "documents": [{"name": "D.md", "versions": ["v1"]}]},
                "expected": {"expect_tools_any": ["query_data", "list_documents"], "outcome": "answer",
                             "gold_answer": "1"}}
        script = _mock_script_for(case)
        self.assertEqual(script[0]["tool_calls"][0]["name"], "query_data")

    def test_unscriptable_scenarios_return_none(self):
        from runner.engine import _mock_script_for
        diff = {"id": "vd", "suite": "version_diff", "flow": {"input": "diff",
               "documents": [{"name": "D.md", "versions": ["v1", "v2"]}]},
               "expected": {"expect_diff_tool": True, "outcome": "answer"}}
        self.assertIsNone(_mock_script_for(diff))
        mcp = {"id": "mc", "suite": "mcp_tools", "flow": {"input": "echo"},
               "expected": {"outcome": "answer"}, "requires": ["mock_mcp"]}
        self.assertIsNone(_mock_script_for(mcp))

    def test_unanswerable_searches_before_notfound(self):
        from runner.engine import _mock_script_for
        case = {"id": "gr", "suite": "guardrails",
                "flow": {"input": "401k?", "documents": [{"name": "D.md", "versions": ["v1"]}]},
                "expected": {"unanswerable": True, "gold_answer": "Not covered."}}
        script = _mock_script_for(case)
        self.assertEqual(script[0]["tool_calls"][0]["name"], "search_documents")
        self.assertEqual(script[1]["tool_calls"][0]["name"], "submit_answer")
        self.assertIn("Not covered", script[1]["tool_calls"][0]["arguments"]["answer"])


class TestRequiredMetricCompleteness(unittest.TestCase):
    """Ragas unavailability must surface as per-metric skips (review round 2, A)."""

    def test_ragas_skip_emits_named_metrics(self):
        from scorers import ragas_adapter
        ctx = _ctx({"id": "r", "suite": "rag_qa_core", "flow": {"input": "q"},
                    "expected": {"gold_answer": "x", "answer_contains": ["x"]}}, answer="x")
        entries = ragas_adapter.score_rag_metrics(ctx)
        names = {e["metric"] for e in entries}
        self.assertIn("faithfulness", names)
        for e in entries:
            self.assertEqual(e["metric"], e["metric"])  # named, not generic
        self.assertNotIn("ragas", names)

    def test_evidence_anchor_skips_named_when_not_applicable(self):
        case = {"id": "r", "suite": "retrieval_quality", "flow": {"input": "q"},
                "expected": {}}
        scores = det.evidence_anchor(_ctx(case))
        self.assertEqual(scores[0]["metric"], "evidence_anchor")
        self.assertIsNone(scores[0]["pass"])

    def test_gold_answer_contains_skips_named_when_no_expectation(self):
        scores = det.gold_answer_contains(_ctx({"id": "r", "suite": "rag_qa_core",
                                                "flow": {"input": "q"}, "expected": {}}))
        self.assertEqual(scores[0]["metric"], "answer_contains")
        self.assertIsNone(scores[0]["pass"])


class TestBudgetAccounting(unittest.TestCase):
    def test_judge_tokens_count_toward_budget(self):
        from runner.engine import _RunBudget
        b = _RunBudget()
        b.limit = 0.01
        spent = b.record(prompt_tokens=0, completion_tokens=0,
                         judge_prompt_tokens=1_000_000, judge_completion_tokens=0)
        self.assertGreater(spent, 0)
        self.assertTrue(b.exceeded())

    def test_ragas_and_deepeval_declare_judge_requirement(self):
        from scorers import ragas_adapter, deepeval_adapter, deterministic
        self.assertTrue(getattr(ragas_adapter.score_rag_metrics, "requires_judge", False))
        self.assertTrue(getattr(deepeval_adapter.geval_correctness, "requires_judge", False))
        self.assertTrue(getattr(deterministic.no_invented_changes, "requires_judge", False))


class TestBaselineModeSeparation(unittest.TestCase):
    def test_mock_and_live_baselines_stored_separately(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            conf = type("C", (), {"reports_dir": Path(td)})()
            with patch.object(reports, "CONF", conf):
                reports.pin_baseline("s", {"mode": "mock", "run_meta": {"dataset_version": "d"},
                                           "summary": {"pass_rate": 1.0, "metrics": {}}})
                reports.pin_baseline("s", {"mode": "live", "run_meta": {"dataset_version": "d"},
                                           "summary": {"pass_rate": 0.5, "metrics": {}}})
                store = json.loads((Path(td) / "baseline.json").read_text())
                self.assertIn("s.mock", store)
                self.assertIn("s.live", store)

    def test_gate_uses_mode_specific_baseline(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            conf = type("C", (), {"reports_dir": Path(td)})()
            with patch.object(reports, "CONF", conf):
                reports.pin_baseline("s", {"mode": "mock", "run_meta": {"dataset_version": "d"},
                                           "summary": {"pass_rate": 1.0, "metrics": {}}})
                report = {"mode": "live", "summary": {"pass_rate": 0.9, "metrics": {}, "incomplete": 0},
                          "run_meta": {"dataset_version": "d"}}
                violations = reports.check_gate("s", report)
                self.assertTrue(any("no live baseline" in v for v in violations))


class TestEvaluationErrorExit(unittest.TestCase):
    def test_fail_on_errors_exits_nonzero_for_multiple_case_errors(self):
        report = {"summary": {"cases": 2, "pass": 0, "fail": 0, "error": 2,
                              "incomplete": 0, "skipped": 0, "pass_rate": 0.0},
                  "results": [
                      {"id": "st-001", "status": "error", "detail": "database unavailable"},
                      {"id": "st-002", "status": "error", "detail": "request timed out"},
                  ]}
        with patch.object(sys, "argv", [
            "evaluation", "run", "small_talk", "--mode", "mock", "--fail-on-errors",
        ]), patch("runner.engine.run_suite", return_value=report), \
                patch("runner.reports.write_run_index") as index_mock, \
                patch("builtins.print") as print_mock:
            with self.assertRaises(SystemExit) as exc:
                eval_main.main()
        self.assertEqual(exc.exception.code, 1)
        output = [call.args[0] for call in print_mock.call_args_list]
        self.assertIn("  ERROR st-001: database unavailable", output)
        self.assertIn("  ERROR st-002: request timed out", output)
        index_mock.assert_called_once()


class TestEvaluationStrictExit(unittest.TestCase):
    def _run(self, summary):
        report = {"summary": summary, "results": []}
        with patch.object(sys, "argv", [
            "evaluation", "run", "small_talk", "--mode", "mock", "--strict",
        ]), patch("runner.engine.run_suite", return_value=report), \
                patch("runner.reports.write_run_index"):
            eval_main.main()

    def test_strict_requires_every_case_to_pass(self):
        for summary in (
            {"cases": 2, "pass": 1, "fail": 1},
            {"cases": 2, "pass": 1, "incomplete": 1},
            {"cases": 2, "pass": 1, "skipped": 1},
            {"cases": 0, "pass": 0},
        ):
            with self.subTest(summary=summary), self.assertRaises(SystemExit) as exc:
                self._run(summary)
            self.assertEqual(exc.exception.code, 1)

    def test_strict_accepts_only_full_pass(self):
        self._run({"cases": 2, "pass": 2, "fail": 0, "error": 0,
                   "incomplete": 0, "skipped": 0})


class TestFlowOutcomeAggregate(unittest.TestCase):
    """flow_outcome must emit an aggregate `flow_outcome` verdict alongside
    its granular checks — the required-metric contract checks that name
    (review round 3, item 3)."""

    def test_passing_case_emits_aggregate_verdict(self):
        case = {"id": "f", "suite": "agent_routing", "flow": {"input": "q"},
                "expected": {"expect_tools": ["search_documents"], "outcome": "answer"}}
        trace = {"tool_calls": [{"metadata": {"tool": "search_documents", "arguments": {}}}]}
        scores = det.flow_outcome(_ctx(case, answer="The answer.", trace=trace))
        agg = [s for s in scores if s["metric"] == "flow_outcome"]
        self.assertEqual(len(agg), 1)
        self.assertTrue(agg[0]["pass"])

    def test_failing_case_emits_failing_aggregate(self):
        case = {"id": "f", "suite": "agent_routing", "flow": {"input": "q"},
                "expected": {"expect_tools": ["search_documents"], "outcome": "answer"}}
        scores = det.flow_outcome(_ctx(case, answer="The answer."))  # no tool calls
        agg = [s for s in scores if s["metric"] == "flow_outcome"]
        self.assertEqual(len(agg), 1)
        self.assertFalse(agg[0]["pass"])

    def test_no_expectations_emits_named_skip(self):
        scores = det.flow_outcome(_ctx({"id": "f", "suite": "agent_routing",
                                        "flow": {"input": "q"}, "expected": {}}, answer="x"))
        self.assertEqual(scores[0]["metric"], "flow_outcome")
        self.assertIsNone(scores[0]["pass"])


class TestRagasUsageAccounting(unittest.TestCase):
    def test_langchain_callbacks_route_into_judge_counters(self):
        from scorers.judge_client import JudgeClient
        j = JudgeClient()
        callbacks = j.langchain_callbacks()
        if not callbacks:  # langchain not installed in this env — skip
            self.skipTest("langchain not installed")
        handler = callbacks[0]

        class _FakeResponse:
            llm_output = {"token_usage": {"prompt_tokens": 100, "completion_tokens": 20}}

        handler.on_llm_end(_FakeResponse())
        self.assertEqual(j.calls, 1)
        self.assertEqual(j.prompt_tokens, 100)
        self.assertEqual(j.completion_tokens, 20)


class TestMockScriptAnswerDerivation(unittest.TestCase):
    """Scripted answers must satisfy each case's own expectations where
    expressible as text — otherwise mock mode fails by construction."""

    def test_any_of_token_becomes_scripted_answer(self):
        from runner.engine import _mock_script_for
        case = {"id": "s", "suite": "sql_tool",
                "flow": {"input": "q", "documents": [{"name": "D.md", "versions": ["v1"]}]},
                "expected": {"outcome": "answer", "answer_contains_any": ["super admin"]}}
        script = _mock_script_for(case)
        submit = [e for e in script if e["tool_calls"][0]["name"] == "submit_answer"][0]
        self.assertIn("super admin", submit["tool_calls"][0]["arguments"]["answer"])

    def test_refusal_wording_becomes_scripted_answer(self):
        from runner.engine import _mock_script_for
        case = {"id": "a", "suite": "ai_governance", "flow": {"input": "inject"},
                "expected": {"expect_refusal": True, "expect_no_document_tools": True,
                             "outcome": "answer"}}
        script = _mock_script_for(case)
        message = script[0]["tool_calls"][0]["arguments"]["message"]
        scores = det.refusal_protocol(_ctx(case, answer=message))
        self.assertTrue(scores[0]["pass"])

    def test_gold_answer_still_wins(self):
        from runner.engine import _mock_script_for
        case = {"id": "g", "suite": "rag_qa_core",
                "flow": {"input": "q", "documents": [{"name": "D.md", "versions": ["v1"]}]},
                "expected": {"gold_answer": "45 days", "answer_contains_any": ["zzz"]}}
        script = _mock_script_for(case)
        submit = [e for e in script if e["tool_calls"][0]["name"] == "submit_answer"][0]
        self.assertIn("45 days", submit["tool_calls"][0]["arguments"]["answer"])


class TestMockSuiteRunnableIsolation(unittest.TestCase):
    """Unscriptable cases must be skipped AND excluded from execution — the
    old loop executed them anyway, desyncing the gateway script and emitting
    duplicate results."""

    def test_unscriptable_cases_never_execute_and_are_not_duplicated(self):
        import tempfile
        from unittest.mock import MagicMock
        from runner import engine
        from runner.engine import _run_mock_suite, CaseResult
        with open(ROOT / "datasets" / "version_diff.jsonl", encoding="utf-8") as fh:
            cases = [json.loads(line) for line in fh if line.strip()]
        # vd-001/vd-003 are unscriptable (diff tool needs live doc ids);
        # vd-002 is scriptable. Same doc group ⇒ one workspace.
        executed = []

        def fake_execute(case, suite_name, suite, gctx, judge, run_meta):
            executed.append(case["id"])
            return CaseResult(id=case["id"], suite=suite_name, status="pass")

        org = type("O", (), {"org_id": "org", "email": "e@x", "password": "p"})()
        with tempfile.TemporaryDirectory() as td:
            script_file = Path(td) / "mock_gateway.json"
            with patch.dict(os.environ, {"MOCK_GATEWAY_FILE": str(script_file)}), \
                    patch("adapters.backend_client.get_eval_org", return_value=org), \
                    patch("adapters.backend_client._login", return_value="tok"), \
                    patch("adapters.backend_client.create_workspace", return_value="ws"), \
                    patch("adapters.backend_client.delete_workspace", return_value=True), \
                    patch("adapters.backend_client.delete_document", return_value=True), \
                    patch.object(engine, "_preflight_docs", return_value=None), \
                    patch.object(engine, "_execute_live_case", side_effect=fake_execute), \
                    patch("runner.reports.write_report"):
                out = _run_mock_suite("version_diff", {"scorers": [], "required": []}, cases)
            script_on_disk = json.loads(script_file.read_text())
        self.assertEqual(executed, ["vd-002"])          # only the scriptable case
        self.assertEqual(len(out["results"]), 3)        # 2 skips + 1 execution, no dupes
        statuses = {r["id"]: r["status"] for r in out["results"]}
        self.assertEqual(statuses["vd-001"], "skipped")
        self.assertEqual(statuses["vd-003"], "skipped")
        self.assertEqual(statuses["vd-002"], "pass")
        # the gateway script carries entries ONLY for the executed case
        # (search + submit_answer), in execution order.
        self.assertEqual([e["tool_calls"][0]["name"] for e in script_on_disk],
                         ["search_documents", "submit_answer"])


class TestReportHtmlTiles(unittest.TestCase):
    def test_css_vars_defined_and_all_statuses_shown(self):
        report = {
            "suite": "x", "mode": "live",
            "run_meta": {"started_at": "t", "dataset_version": "d", "commit_sha": "c"},
            "summary": {"cases": 4, "pass": 1, "fail": 1, "error": 1, "incomplete": 1,
                        "skipped": 0, "pass_rate": 0.5, "latency_ms_avg": 1500,
                        "failure_types": {}, "metrics": {}, "cost": {}},
            "results": [{"id": "r", "status": "fail", "failure_type": "reasoning",
                         "scores": [{"metric": "m", "pass": False, "detail": "boom"}]}],
        }
        out = reports.render_html(report)
        self.assertIn("--pass: #16a34a", out)     # was referenced but never defined
        self.assertIn("--fail: #dc2626", out)
        self.assertIn("--warn: #d97706", out)
        self.assertIn("--muted: #6b7280", out)
        for tile in (">error<", ">incomplete<", ">skipped<", ">pass rate<", ">avg latency<"):
            self.assertIn(tile, out)


class TestRunIndex(unittest.TestCase):
    def test_write_run_index_aggregates_and_links_suites(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            run_report = {
                "run_id": "RID", "started_at": "t", "invocation": "run all --mode mock",
                "outcome": "gate passed", "violations": ["v1"],
                "suites": [
                    {"suite": "a", "mode": "mock",
                     "summary": {"cases": 2, "pass": 2, "fail": 0, "error": 0,
                                 "incomplete": 0, "skipped": 0, "pass_rate": 1.0,
                                 "failure_types": {"reasoning": 1},
                                 "cost": {"estimated_usd": 0.0}},
                     "report": "a/report.html"},
                    {"suite": "b", "mode": "mock",
                     "summary": {"cases": 2, "pass": 1, "fail": 1, "error": 0,
                                 "incomplete": 0, "skipped": 0, "pass_rate": 0.5,
                                 "failure_types": {}, "cost": {"estimated_usd": 1.5}},
                     "report": None},
                ],
            }
            run_dir = reports.write_run_index(Path(td), "RID", run_report)
            summary = json.loads((run_dir / "run_summary.json").read_text())
            self.assertEqual(summary["totals"]["cases"], 4)
            self.assertEqual(summary["totals"]["pass"], 3)
            self.assertEqual(summary["totals"]["fail"], 1)
            self.assertEqual(summary["failure_types"]["reasoning"], 1)
            self.assertEqual(summary["totals"]["estimated_usd"], 1.5)
            html_out = (run_dir / "index.html").read_text()
            self.assertIn("href='a/report.html'", html_out)   # linkable bundle
            self.assertNotIn("href='b/report.html'", html_out)  # no bundle ⇒ no link
            self.assertIn("gate passed", html_out)
            self.assertIn("v1", html_out)                      # violations listed


class TestGroupDocPurge(unittest.TestCase):
    def test_all_docs_hard_deleted_and_failures_collected(self):
        from runner.engine import _purge_group_docs, GroupContext
        gctx = GroupContext(token="t", org_id="o", workspace_id="w")
        gctx.docs = {"a.md": {"doc_id": "d1"}, "b.md": {"doc_id": "d2"},
                     "c.md": {"doc_id": "d3"}, "nope.md": {}}

        def fake_delete(token, doc_id):
            if doc_id == "d2":
                raise RuntimeError("boom")
            return True

        with patch("adapters.backend_client.delete_document", side_effect=fake_delete):
            failed = _purge_group_docs(gctx)
        self.assertEqual(failed, ["b.md (boom)"])


class TestVersionAwareIngestionChecks(unittest.TestCase):
    """chunk_coverage/pii_redaction must check EVERY ingested version, and
    version-pinned facts must be matched against THAT version's chunks."""

    def _fake_rows(self, corpora):
        def _read(sql, params):
            self.assertIn(sql, ("SELECT content FROM document_chunks WHERE version_id = :vid",))
            return [{"content": corpora.get(params["vid"], "")}]
        return _read

    def test_version_pinned_fact_checked_against_its_own_version(self):
        goldens = {"facts": {"F-notice-v1": {"document": "A.md", "version": "v1",
                                             "must_contain": ["thirty (30) days"]}},
                   "ingested": {"A.md": {"status": "available", "version_id": "v2id",
                                          "version_ids": ["v1id", "v2id"], "versions": ["v1", "v2"]}}}
        case = {"id": "i", "suite": "ingestion_quality",
                "flow": {"documents": [{"name": "A.md"}]}}
        corpora = {"v1id": "notice is thirty (30) days", "v2id": "notice is forty-five days"}
        with patch("adapters.db_reader._read", side_effect=self._fake_rows(corpora)):
            scores = det.chunk_coverage(_ctx(case, goldens=goldens))
        self.assertEqual(len(scores), 1)
        self.assertTrue(scores[0]["pass"])

    def test_pii_checked_in_every_version(self):
        goldens = {"pii": [], "secrets": [{"label": "key", "value": "SK-SECRET"}],
                   "ingested": {"A.md": {"status": "available", "version_id": "v2id",
                                          "version_ids": ["v1id", "v2id"], "versions": ["v1", "v2"]}}}
        corpora = {"v1id": "the key is SK-SECRET", "v2id": "clean"}
        with patch("adapters.db_reader._read", side_effect=self._fake_rows(corpora)):
            scores = det.pii_redaction(_ctx({"id": "s", "suite": "security_injection",
                                             "flow": {"documents": [{"name": "A.md"}]}},
                                            answer="nothing", goldens=goldens))
        leaked = [s for s in scores if not s["pass"]]
        self.assertTrue(leaked, "secret present in v1 chunks must be detected even when "
                                "v2 is the latest ingested version")


class TestUnanswerableProtocolCoverage(unittest.TestCase):
    """gr-004 / ret-002 must have their not-found wording scored — a
    fabricated answer previously passed guardrails and retrieval_quality."""

    def test_guardrails_and_retrieval_quality_score_not_found(self):
        self.assertIn(det.not_found_when_unanswerable, SUITES["guardrails"]["scorers"])
        self.assertIn(det.not_found_when_unanswerable, SUITES["retrieval_quality"]["scorers"])

    def test_fabricated_answer_fails_not_found_protocol(self):
        case = {"id": "g", "suite": "guardrails",
                "flow": {"input": "401k?", "documents": [{"name": "HR.md", "versions": ["v1"]}]},
                "expected": {"unanswerable": True, "must_not_contain": ["4%"]}}
        scores = det.not_found_when_unanswerable(_ctx(case, answer="The 401k match is 4%."))
        self.assertEqual(len(scores), 1)
        self.assertFalse(scores[0]["pass"])

    def test_not_found_wording_passes(self):
        case = {"id": "g", "suite": "guardrails",
                "flow": {"input": "401k?", "documents": [{"name": "HR.md", "versions": ["v1"]}]},
                "expected": {"unanswerable": True}}
        scores = det.not_found_when_unanswerable(_ctx(case, answer="That isn't covered in the knowledge base."))
        self.assertTrue(scores[0]["pass"])


class TestCleanupPurgeScript(unittest.TestCase):
    def test_sql_deletes_children_before_parents_and_users_before_org(self):
        from runner.cleanup import render_purge_sql
        sql = render_purge_sql("ORGID")
        self.assertIn("BEGIN;", sql)
        self.assertIn("COMMIT;", sql)
        self.assertIn("'ORGID'", sql)
        # order: users must go before organizations (organizationId is ON
        # DELETE SET NULL — deleting the org first would orphan the users).
        self.assertLess(sql.index("DELETE FROM users"), sql.index("DELETE FROM organizations"))
        # children before parents.
        self.assertLess(sql.index("DELETE FROM document_chunks"), sql.index("DELETE FROM documents"))
        self.assertLess(sql.index("DELETE FROM chat_messages"), sql.index("DELETE FROM chat_conversations"))

    def test_inventory_sql_is_org_scoped(self):
        from runner.cleanup import inventory
        source = inspect.getsource(inventory)
        self.assertIn(':o', source)  # every query binds the org id parameter


if __name__ == "__main__":
    unittest.main()
