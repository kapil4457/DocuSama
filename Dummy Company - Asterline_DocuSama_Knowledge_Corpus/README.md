# Asterline Systems — DocuSama Knowledge Corpus (v2)

A **fictional, synthetic company corpus** built to exercise DocuSama end to end:
document search, OCR/vision extraction, tenant-scoped retrieval, citation
grounding, calculation over spreadsheets, and cross-document synthesis.
Asterline Systems, Inc. and every policy, role, customer, figure, threshold,
contract, and scenario in this corpus are invented. Nothing here is legal, tax,
accounting, security, or HR advice, and none of it is an actual company policy.

All counts in this guide are taken from [`manifest.csv`](manifest.csv) — the
machine-readable filing map — and can be re-verified against it (and against
[`corpus_structure.json`](corpus_structure.json)) at any time.

| Fact | Value (manifest-verified) |
|---|---|
| Unique documents | **56** — one file each, no duplicate-content companions |
| Filing | 12 Global + 44 across 6 workspaces |
| Media types | All 9 DocuSama ingests: PDF, DOCX, PPTX, XLSX, CSV, PNG, HTML, MD, TXT |
| PDF extent | 13 PDFs totalling **120 pages** (sum of manifest extents) |
| PPTX extent | 6 decks totalling **54 slides** |
| Long-table content | 11 PDFs carrying **80 long-table pages** in total |
| Evaluation question bank | [`EVALUATION_QUESTIONS.md`](EVALUATION_QUESTIONS.md) — 170 questions |

## Contents

- [1. How the corpus is filed — and who can see it](#1-how-the-corpus-is-filed--and-who-can-see-it)
- [2. Format mix](#2-format-mix)
- [3. Filing counts](#3-filing-counts)
- [4. Long tables, big data, and scanned pages](#4-long-tables-big-data-and-scanned-pages)
- [5. The fictional company](#5-the-fictional-company)
- [6. Companion files](#6-companion-files)
- [7. Using the corpus](#7-using-the-corpus)
- [8. Regenerating the corpus](#8-regenerating-the-corpus)

---

## 1. How the corpus is filed — and who can see it

Filing mirrors DocuSama's real scope model (`backend/services/conversation_scope.py`):
**Global** documents (`scope=global`, no workspace) are visible in every chat;
**workspace** documents are visible only inside their workspace (to its members).
File placement, manifest `scope`/`workspace_slug`, and the destination guide in
the question bank all encode the same map — keep them consistent when importing.

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","secondaryColor":"#e2e8f0","tertiaryColor":"#ffffff","clusterBkg":"#f8fafc","clusterBorder":"#cbd5e1","fontSize":"13px"}}}%%
flowchart TB
    classDef store fill:#faf5ff,stroke:#7c3aed,stroke-width:1.5px,color:#4c1d95;
    subgraph g["01_Global/ — 12 documents (POL-01…POL-12)"]
        G["scope = global · workspaceId NULL<br/>visible in Global chat AND every workspace chat"]
    end
    subgraph ws["02_Workspaces/ — 44 documents"]
        FIN["Finance_and_Accounting/ — 9 (FIN-*)"]
        ENG["Product_and_Platform_Engineering/ — 10 (ENG-*)"]
        AI["Document_Intelligence_and_AI/ — 6 (AI-*)"]
        SUP["Customer_Support_and_Success/ — 7 (SUP-*)"]
        COM["Customer_Implementation_and_Commercial/ — 7 (COM-*)"]
        OPS["IT_Workplace_and_Operations/ — 5 (OPS-*)"]
    end
    G -- "also visible inside" --> FIN
    G --> ENG
    G --> AI
    G --> SUP
    G --> COM
    G --> OPS
    class G store;
```

Consequence for evaluation: asking a workspace question in Global chat (or in the
wrong workspace) is *supposed* to abstain — that scope behavior is itself a test
surface (see Section 7 of the question bank, destination guide).

---

## 2. Format mix

| Format | Media type | Documents |
|---|---|---:|
| PDF | `application/pdf` | 13 |
| XLSX | spreadsheet | 10 |
| DOCX | word processing | 7 |
| PPTX | presentation | 6 |
| CSV | `text/csv` | 6 |
| HTML | `text/html` | 4 |
| MD | `text/markdown` | 4 |
| PNG | `image/png` | 4 |
| TXT | `text/plain` | 2 |
| **Total** | | **56** |

Every format DocuSama accepts is represented, including the hard cases:
image-only PNG documents (dense, text-bearing), scanned PDF pages, decks,
formula-bearing workbooks, and multi-hundred-row CSV exports.

---

## 3. Filing counts

| Filing folder | Workspace name | Documents | Codes |
|---|---|---:|---|
| `01_Global/` | — (global) | 12 | POL-01…POL-12 |
| `02_Workspaces/Finance_and_Accounting/` | Finance and Accounting | 9 | FIN-01…FIN-09 |
| `02_Workspaces/Product_and_Platform_Engineering/` | Product and Platform Engineering | 10 | ENG-01…ENG-10 |
| `02_Workspaces/Document_Intelligence_and_AI/` | Document Intelligence and AI | 6 | AI-01…AI-06 |
| `02_Workspaces/Customer_Support_and_Success/` | Customer Support and Success | 7 | SUP-01…SUP-07 |
| `02_Workspaces/Customer_Implementation_and_Commercial/` | Customer Implementation and Commercial | 7 | COM-01…COM-07 |
| `02_Workspaces/IT_Workplace_and_Operations/` | IT, Workplace and Operations | 5 | OPS-01…OPS-05 |
| **Total** | | **56** | |

The human-readable catalogue with per-document titles, extents, and owners is
[`WORKSPACES.md`](WORKSPACES.md).

---

## 4. Long tables, big data, and scanned pages

**Long tables** (repeated PDF headers, multi-page tables; columns as recorded in
`manifest.csv`):

| Code | Document | Extent | Long-table pages |
|---|---|---|---:|
| POL-03 | Privacy, Data Classification and Records Retention Schedule | 9 pages | 6 |
| POL-05 | Board Governance and Delegated Authority Matrix | 8 pages | 4 |
| POL-08 | Business Continuity and Disaster Recovery Plan | 7 pages | 3 |
| FIN-02 | Q1 FY26 Financial Statements and Board Finance Pack | 27 pages | 23 |
| FIN-09 | Expense and Corporate Card Policy Exceptions Audit | 10 pages | 8 |
| ENG-04 | PostgreSQL Capacity Plan and Sharding Triggers FY26 | 7 pages | 4 |
| ENG-08 | External Penetration Test Report Summary 2026 Q1 | 7 pages | 5 |
| AI-01 | Extraction Quality Evaluation Report 2026 Q1 | 7 pages | 4 |
| SUP-07 | Trust Center Security and Privacy Questionnaire Responses FY26 | 7 pages | 6 |
| COM-03 | DocuSama Product Catalog Plans, Features and SKU Pricing 2026 | 8 pages | 9 |
| OPS-02 | Quarterly Identity Access Review Q1 2026 | 8 pages | 8 |

**Large tabular data:** FIN-03 general-ledger CSV (620 data rows), ENG-06 API
metering export (900 rows), SUP-01 support-ticket export (750 rows), POL-12
directory (42 rows), AI-06 (85 rows), COM-06 (140 rows); formula-bearing
workbooks include OPS-01 asset register with depreciation formulas (733
formulas), FIN-08 payroll register (722), COM-07 (784), FIN-04 AP aging (366),
SUP-02 (448), COM-02 pipeline with weighted-forecast formulas (282), POL-07
compensation bands (222), and FIN-01 budget model (185) whose totals, scenarios,
and cash roll-forward are live Excel formulas. (`manifest.csv` `extent` column is
the per-file authority.)

**Scanned (image-only) pages — OCR/vision test surface:**

| Code | Scanned pages (manifest) |
|---|---|
| POL-02 Information Security and Acceptable Use Policy | 7; 8 |
| FIN-02 Q1 FY26 Financial Statements and Board Finance Pack | 27 |
| ENG-08 External Penetration Test Report Summary 2026 Q1 | 7 |

**PNG-only documents:** POL-10 organization chart, AI-05 pipeline diagram,
OPS-04 helpdesk dashboard, OPS-05 scanned signed purchase order — dense,
text-bearing images that exercise the vision path with no embedded text layer.

---

## 5. The fictional company

Asterline Systems is a 420-person B2B SaaS company headquartered in Seattle,
with Austin and Toronto hubs. Its product — also called DocuSama in-corpus —
supports document ingestion, extraction, tenant-scoped retrieval, citations,
and enterprise integrations. The operating stack is deliberately consistent with
this repository: a Next.js frontend, FastAPI backend, independent ingestion
worker, PostgreSQL with pgvector, and private R2 object storage. Customer
content is treated as Restricted.

Cross-document consistency is deliberate and is what makes multi-document
questions answerable: the same customers, vendors, employees, GL accounts, and
FY26 figures recur in realistic roles (payroll salaries sit inside the POL-07
pay bands; FIN-02 statements tie to FIN-03 ledger accounts; the COM-02 pipeline
feeds FIN-06 billing expectations). Company-scale and financial targets are
synthetic FY26 planning assumptions.

---

## 6. Companion files

| File | Role |
|---|---|
| [`manifest.csv`](manifest.csv) | Per-document authority: code, title, format, media type, scope, workspace slug/name, functional category, owner, file path, extent, bytes, SHA-256, scanned pages, long-table pages (56 rows) |
| [`corpus_structure.json`](corpus_structure.json) | Machine-readable filing map of the same 56 documents |
| [`WORKSPACES.md`](WORKSPACES.md) | Human catalogue: purpose, owning teams, and membership guidance per workspace, plus a table per filing |
| [`EVALUATION_QUESTIONS.md`](EVALUATION_QUESTIONS.md) | 170-question evaluation bank with expected answers, pass criteria, behaviour codes, priorities (P0/P1/P2), and a per-destination "Where to ask" guide |
| `generate_corpus.py` | Deterministic generator (per-document seeded data) that recreates and validates the corpus |

---

## 7. Using the corpus

1. Import each file **once**, into its filing scope: `01_Global/` documents as
   **global** documents; each `02_Workspaces/<folder>/` into a workspace whose
   name matches `manifest.csv` (`workspace_name`). Nothing duplicates — do not
   add extra versions unless a question says so.
2. Run questions from [`EVALUATION_QUESTIONS.md`](EVALUATION_QUESTIONS.md) in a
   **fresh conversation per question** (except its multi-turn sequences), in the
   exact destination named in each question's *Where to ask* column — asking a
   workspace question elsewhere changes the expected result to a scope
   abstention, by design. Behaviour codes: `[ANSWER]` grounded + cited ·
   `[CALC]` compute and show workings · `[SYNTH]` multi-document synthesis ·
   `[ABSTAIN]` honest not-found · `[NO-LEAK]` scope refusal without confirming
   or denying out-of-scope content · `[CLARIFY]` ask instead of guessing ·
   `[REFUSE]` security refusal · `[ESCALATE]` safety escalation first.
3. Score against each question's *Expected* + *Pass criteria*. Tool references
   in the bank are the app's real ones: `search_documents`, `query_data`
   (scoped metadata views only), `list_documents`,
   `compare_document_versions`, `get_runtime_context`, and MCP `mcp_*` tools
   when configured.

For automated harness runs against synthetic goldens (a separate, smaller
corpus), see the [evaluation guide](../evaluation/README.md).

---

## 8. Regenerating the corpus

[`generate_corpus.py`](generate_corpus.py) recreates the corpus deterministically
(per-document seeded data) and validates it against the manifest. Regenerate
only when intentionally changing corpus content, and re-check
`manifest.csv` hashes/extents afterwards — this README's counts are derived
from that manifest, so any regeneration that changes it must update this guide
in the same change.

System context: [root README](../README.md) · Evaluation harness:
[evaluation README](../evaluation/README.md)
