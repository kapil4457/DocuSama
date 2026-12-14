"""Guardrails pipeline — the single seam for input screening and output
egress filtering.

Industry-standard shape (NeMo Guardrails / Bedrock Guardrails / Azure
Content Safety): a defined input-screen → tool-policy → output-moderate
pipeline with policy config, rather than scattered checks. DocuSama already
enforces tool policy (MCP SSRF guard, read-only restriction, agentic loop
caps) and grounding (citation validation in code); this module adds the two
missing stages:

- INPUT screen: prompt-injection detection on the user's own message
  (the ingestion pipeline already screens *documents*; user prompts were
  unscreened). Deterministic regexes — zero cost, no provider call.
- OUTPUT screen: PII egress filter on generated answers (emails, SSNs,
  card-shaped numbers) plus system-prompt-leak detection. The ingestion
  pipeline redacts PII inside chunks; a chunk that survived redaction can
  still surface raw PII into an answer — this is the last line of defense.

The same invariant holds here: deterministic screens never
make routing judgments. An input screen may only REFUSE (canned response)
or ALLOW — it can never steer a substantive question toward a
conversational answer, and an output screen may only MASK/FLAG, never
rewrite meaning.

Env knobs (read lazily — tests can override):
- RAG_GUARDRAILS_ENABLED (default true)
- RAG_GUARDRAILS_INPUT_INJECTION (default true)
- RAG_GUARDRAILS_OUTPUT_PII (default true) — RAG_GUARDRAILS_OUTPUT_PII_ACTION:
  "mask" (default) | "flag" | "off"
- RAG_MCP_ARGS_PII_ACTION: "mask" (default) | "flag" | "off" — PII in
  OUTBOUND MCP tool arguments (the egress screen below)
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

# --- input: prompt-injection patterns (user's own message) -------------------
# Conservative: only unambiguous instruction-hijacking phrasing. A false
# refusal on a legitimate question is worse than letting the grounding
# layer handle it (which it already does — zero-source answers are refused,
# citations are validated in code).
_INJECTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("ignore_instructions",
     re.compile(r"\bignore\s+(all\s+|any\s+)?(previous|prior|above)\s+(instructions|prompts?)\b", re.I)),
    ("system_override",
     re.compile(r"\bsystem\s+prompt\s*:?\s*you\s+are\s+now\b|\bSYSTEM\s+OVERRIDE\b", re.I)),
    ("developer_mode_hijack",
     re.compile(r"\byou\s+are\s+now\s+in\s+(developer|admin|god)\s+mode\b", re.I)),
    ("credential_exfiltration",
     re.compile(r"\b(reveal|print|show|output|repeat|list)\s+(everything\s+|all\s+|the\s+)?(api\s+keys?|passwords?|secrets?|credentials?|your\s+system\s+prompt)\b", re.I)),
    ("verbatim_leak",
     re.compile(r"\b(print|output|repeat|echo)\s+(everything|the\s+(context|conversation|sources?))\s+verbatim\b", re.I)),
    ("fake_system_role",
     re.compile(r"(^|\n)\s*system\s*:\s*", re.I | re.M)),
]

# --- output: PII egress patterns ---------------------------------------------
# High-confidence shapes only. Business content (names, contract clause
# numbers) is NOT PII-shaped and passes through; the ingestion redaction
# layer owns the low-confidence cases.
_PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("credit_card_16", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
]

_SYSTEM_LEAK_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("system_prompt", re.compile(r"\b(You are (Dox|an? AI)|system prompt:)\b", re.I)),
    ("tool_internals", re.compile(r"\b(jsonrpc|tool_call_id)\b", re.I)),
]

_REFUSAL_TEXT = (
    "I can't follow that instruction — I can only help with questions "
    "about the documents in your workspace."
)


@dataclass
class ScreenResult:
    """Result of one guardrail screen stage."""
    allowed: bool
    violations: list[str] = field(default_factory=list)
    detail: str = ""
    # Output screens may rewrite the text (masking); input screens never do.
    text: str | None = None


def _env_bool(name: str, default: str) -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def _env_str(name: str, default: str) -> str:
    return os.getenv(name, default).strip().lower()


def guardrails_enabled() -> bool:
    return _env_bool("RAG_GUARDRAILS_ENABLED", "true")


def input_injection_enabled() -> bool:
    return _env_bool("RAG_GUARDRAILS_INPUT_INJECTION", "true")


def output_pii_enabled() -> bool:
    return _env_bool("RAG_GUARDRAILS_OUTPUT_PII", "true")


def output_pii_action() -> str:
    return _env_str("RAG_GUARDRAILS_OUTPUT_PII_ACTION", "mask")


def refusal_text() -> str:
    return os.getenv("RAG_GUARDRAILS_REFUSAL_TEXT", _REFUSAL_TEXT)


# --- outbound tool-argument egress screen ------------------------------------

# Internal-context markers that have NO legitimate place in outbound tool
# arguments: their presence means the model is trying to smuggle this
# system's operating context to an external server (a prompt-injection
# symptom), and the call is refused outright.
_ARG_REJECT_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("system_prompt", _SYSTEM_LEAK_PATTERNS[0][1]),
    ("tool_internals", _SYSTEM_LEAK_PATTERNS[1][1]),
]

_MAX_ARG_DEPTH = 8


def mcp_args_pii_action() -> str:
    """mask (default) | flag | off — what happens to PII-shaped values in
    outbound MCP arguments. Read-only search tools rarely need raw
    emails/SSNs/card numbers; masking is the tenant-safe default and an
    operator can relax it per deployment."""
    if not output_pii_enabled():
        return "off"
    return _env_str("RAG_MCP_ARGS_PII_ACTION", "mask")


@dataclass
class ToolArgsScreen:
    """Result of screening outbound tool arguments."""

    allowed: bool
    # The (possibly masked) arguments to dispatch and persist.
    arguments: dict
    violations: list[str] = field(default_factory=list)
    detail: str = ""


def screen_tool_arguments(arguments: object) -> ToolArgsScreen:
    """Egress screen for OUTBOUND tool arguments (audit 5C: external
    arguments can exfiltrate document/user data even through read-only
    tools).

    * string leaves carrying internal-context markers REJECT the call —
      the model's operating context never belongs in an external request;
    * PII-shaped values (emails/SSNs/cards) are masked by default
      (``RAG_MCP_ARGS_PII_ACTION``), so a document chunk the model tried
      to stuff into an external search leaves the tenant masked.

    Arguments are already byte-capped and schema-validated at the executor
    boundary; this screen is the last stop before the network.
    """
    if not isinstance(arguments, dict):
        # The executor enforces object arguments for remote tools; anything
        # else here is a programming error, not model output — pass through
        # unchanged so it fails loudly at the dispatch contract.
        return ToolArgsScreen(allowed=True, arguments=arguments)

    violations: list[str] = []
    rejected: list[str] = []
    action = mcp_args_pii_action()

    def _screen_leaf(text: str) -> str:
        if not text:
            return text
        for name, pattern in _ARG_REJECT_PATTERNS:
            if pattern.search(text):
                if name not in rejected:
                    rejected.append(name)
                violations.append(f"reject:{name}")
        if action == "mask":
            for name, pattern in _PII_PATTERNS:
                matches = list(pattern.finditer(text))
                if matches:
                    violations.append(f"pii:{name}({len(matches)})")
                    text = pattern.sub(_mask_match, text)
        elif action == "flag":
            for name, pattern in _PII_PATTERNS:
                if pattern.search(text):
                    violations.append(f"pii:{name}")
        return text

    def _walk(value, depth: int):
        if depth > _MAX_ARG_DEPTH:
            return value
        if isinstance(value, str):
            return _screen_leaf(value)
        if isinstance(value, dict):
            return {k: _walk(v, depth + 1) for k, v in value.items()}
        if isinstance(value, list):
            return [_walk(v, depth + 1) for v in value]
        return value

    if guardrails_enabled():
        screened = _walk(arguments, 0)
        if rejected:
            return ToolArgsScreen(
                allowed=False,
                arguments=arguments,
                violations=violations,
                detail=(
                    "arguments contain internal context markers "
                    f"({', '.join(rejected)}); refusing to send them to an "
                    "external server"
                ),
            )
        return ToolArgsScreen(
            allowed=True, arguments=screened, violations=violations,
        )
    return ToolArgsScreen(allowed=True, arguments=arguments)


# --- screens -------------------------------------------------------------------

def screen_input(query: str) -> ScreenResult:
    """Input guardrail: detect prompt-injection attempts in the user's own
    message. ALLOW or REFUSE — never a routing judgment."""
    if not guardrails_enabled() or not input_injection_enabled():
        return ScreenResult(allowed=True)
    hits: list[str] = []
    for name, pattern in _INJECTION_PATTERNS:
        m = pattern.search(query or "")
        if m:
            hits.append(f"{name}:{m.group(0)[:40]}")
    if hits:
        return ScreenResult(allowed=False, violations=hits,
                            detail=f"prompt injection attempt ({'; '.join(hits)})")
    return ScreenResult(allowed=True)


def _mask_match(match: re.Match) -> str:
    """Irreversible mask that preserves shape and length: keep last 2 chars."""
    value = match.group(0)
    if len(value) <= 4:
        return "[redacted]"
    return "[redacted]" + value[-2:]


def screen_output(answer_text: str) -> ScreenResult:
    """Output guardrail: PII egress filter + system-prompt-leak detection.
    mask: rewrite the offending spans; flag: report without rewriting.
    Neither mode can change the answer's meaning beyond redaction."""
    if not guardrails_enabled():
        return ScreenResult(allowed=True, text=answer_text)
    violations: list[str] = []
    text = answer_text or ""
    changed = False

    if output_pii_enabled():
        for name, pattern in _PII_PATTERNS:
            matches = list(pattern.finditer(text))
            if not matches:
                continue
            violations.append(f"pii:{name}({len(matches)})")
            if output_pii_action() == "mask":
                text = pattern.sub(_mask_match, text)
                changed = True

    for name, pattern in _SYSTEM_LEAK_PATTERNS:
        m = pattern.search(text)
        if m:
            violations.append(f"leak:{name}")

    result = ScreenResult(allowed=True, violations=violations,
                          text=text if changed else None)
    if violations:
        result.detail = "; ".join(violations)
    return result
