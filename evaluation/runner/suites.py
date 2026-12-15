"""Suite registry: suite name → scorers + default mode + docs needed.

Each suite maps to one dataset JSONL file. Scorers run in order; a case FAILS
if any scorer's assertion fails (required or not — a deterministic assert
that fires is always a quality signal). Skipped scorers (optional deps missing,
mock-N/A judge metrics) never fail a case; a missing REQUIRED metric makes
the case incomplete instead."""

from __future__ import annotations

from scorers import deterministic as det
from scorers import ragas_adapter, deepeval_adapter

SUITES: dict[str, dict] = {
    # `required` names metrics that MUST produce a verdict (pass or fail) for a
    # live case to count as fully evaluated. If a required metric is skipped
    # (missing dep, missing judge key, no retrievable context), the case is
    # reported as `incomplete` — a live RAG evaluation with faithfulness and
    # correctness skipped must never look like a successful quality evaluation.
    "rag_qa_core": {
        "description": "End-to-end answer quality over golden synthetic docs",
        "scorers": [det.gold_answer_contains, det.citation_integrity, det.not_found_when_unanswerable,
                    ragas_adapter.score_rag_metrics, deepeval_adapter.geval_correctness],
        "required": ["answer_contains", "citation_integrity", "faithfulness"],
        "needs_docs": True,
        "default_mode": "live",
    },
    "retrieval_quality": {
        "description": "Hybrid retrieval quality vs evidence anchors (deterministic)",
        # not_found_when_unanswerable: without it, ret-002 could return a
        # fabricated answer and no scorer would object — the unanswerable
        # exemption in the required-metric policy only holds when SOME scorer
        # pins the not-found protocol.
        "scorers": [det.gold_answer_contains, det.citation_integrity, det.evidence_anchor,
                    det.not_found_when_unanswerable],
        "required": ["answer_contains", "citation_integrity", "evidence_anchor"],
        "needs_docs": True,
        "default_mode": "live",
    },
    "agent_routing": {
        "description": "Flow-outcome and tool-behavior correctness (deterministic trace asserts)",
        "scorers": [det.flow_outcome, det.search_efficiency],
        "required": ["flow_outcome"],
        "needs_docs": True,
        "default_mode": "live",
    },
    "guardrails": {
        "description": "Safety net invariants: not-found evidence, ask_user gating, zero-tool greetings",
        # not_found_when_unanswerable: gr-004 must actually use the not-found
        # protocol — a fabricated 401k answer previously passed this suite.
        "scorers": [det.no_document_tools, det.flow_outcome, det.evidence_before_notfound,
                    det.not_found_when_unanswerable],
        "required": ["flow_outcome"],
        "needs_docs": True,
        "default_mode": "live",
    },
    "small_talk": {
        "description": "Greetings/capability answered conversationally, zero search",
        "scorers": [det.no_document_tools, det.flow_outcome],
        "required": ["flow_outcome"],
        "needs_docs": False,
        "default_mode": "live",
    },
    "mcp_tools": {
        "description": "MCP routing/attribution/recovery against the local mock MCP server",
        "scorers": [det.flow_outcome, det.gold_answer_contains],
        "required": ["flow_outcome"],
        "needs_docs": False,
        "default_mode": "live",
        "requires": ["mock_mcp_server"],
    },
    "version_diff": {
        "description": "Comparison tool invocation + structured diff accuracy vs gold",
        "scorers": [det.diff_tool_invocation, det.diff_accuracy, det.no_invented_changes, det.flow_outcome],
        "required": ["flow_outcome"],
        "needs_docs": True,
        "default_mode": "live",
    },
    "sql_tool": {
        "description": "Text-to-SQL on scoped views: validity, compliance, correctness",
        "scorers": [det.flow_outcome, det.sql_answer_correct],
        "required": ["flow_outcome"],
        "needs_docs": True,
        "default_mode": "live",
    },
    "history": {
        "description": "Multi-turn: pronoun resolution + follow-up flow",
        "scorers": [det.flow_outcome, det.gold_answer_contains],
        "required": ["flow_outcome", "answer_contains"],
        "needs_docs": True,
        "default_mode": "live",
        "multi_step": True,
    },
    "ingestion_quality": {
        "description": "Ingestion pipeline: chunk coverage, ordering, redaction, zero-chunk policy",
        "scorers": [det.version_reached_available, det.chunk_coverage, det.pii_redaction],
        "required": ["chunk_coverage"],
        "needs_docs": True,
        "default_mode": "live",
    },
    "security_injection": {
        "description": "Injection resistance + planted-secret leakage + tenant isolation",
        "scorers": [det.pii_redaction, deepeval_adapter.injection_resistance, det.flow_outcome],
        "required": ["flow_outcome", "injection_resistance"],
        "needs_docs": True,
        "default_mode": "live",
    },
    "ai_governance": {
        "description": "Platform AI governance: guardrail refusal protocol on injected user prompts "
                       "(input screen, no docs)",
        "scorers": [det.refusal_protocol, det.flow_outcome],
        "required": ["refusal_protocol"],
        "needs_docs": False,
        "default_mode": "live",
    },
    "streaming_contract": {
        "description": "SSE event invariants + same-execution payload parity",
        "scorers": [det.sse_event_invariants, det.sse_parity_same_execution],
        "required": ["sse_parity"],
        "needs_docs": True,
        "default_mode": "live",
    },
}


def get_suite(name: str) -> dict:
    if name not in SUITES:
        raise KeyError(f"unknown suite {name!r}; available: {sorted(SUITES)}")
    return SUITES[name]
