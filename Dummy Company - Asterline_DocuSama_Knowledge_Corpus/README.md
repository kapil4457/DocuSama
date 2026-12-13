# Asterline Systems DocuSama Knowledge Corpus (v2 — unique documents)

This is a **fictional, synthetic company corpus** created for document-search,
OCR, retrieval, citation, and cross-document evaluation. Asterline Systems,
Inc. and every policy, employee role, customer, figure, threshold, contract,
and scenario here are invented. The material is not legal, tax, accounting,
security, or HR advice and is not an actual company policy.

## What changed in v2

Every file is now a **standalone unique logical document** — there are no
duplicate-content companions. The corpus is 56 documents in one file
each, covering all nine media types DocuSama ingests, filed Global (12) or in
six team workspaces (44). Import all 56 files; nothing duplicates.

Format mix:

  - **CSV**: 6
  - **DOCX**: 7
  - **HTML**: 4
  - **MD**: 4
  - **PDF**: 13
  - **PNG**: 4
  - **PPTX**: 6
  - **TXT**: 2
  - **XLSX**: 10

Filing counts: {'Global': 12, 'Finance_and_Accounting': 9, 'Product_and_Platform_Engineering': 10, 'Document_Intelligence_and_AI': 6, 'Customer_Support_and_Success': 7, 'Customer_Implementation_and_Commercial': 7, 'IT_Workplace_and_Operations': 5}.

## Long tables and complex data

Several documents carry very long tables that span multiple pages (PDF
headers repeat on each page) or hundreds of spreadsheet/CSV rows:

  - `POL-03` Privacy, Data Classification and Records Retention Schedule — 6 pages of long-table content (PDF)
  - `POL-05` Board Governance and Delegated Authority Matrix — 4 pages of long-table content (PDF)
  - `POL-08` Business Continuity and Disaster Recovery Plan — 3 pages of long-table content (PDF)
  - `FIN-02` Q1 FY26 Financial Statements and Board Finance Pack — 23 pages of long-table content (PDF)
  - `FIN-09` Expense and Corporate Card Policy Exceptions Audit — 8 pages of long-table content (PDF)
  - `ENG-04` PostgreSQL Capacity Plan and Sharding Triggers FY26 — 4 pages of long-table content (PDF)
  - `ENG-08` External Penetration Test Report Summary 2026 Q1 — 5 pages of long-table content (PDF)
  - `AI-01` Extraction Quality Evaluation Report 2026 Q1 — 4 pages of long-table content (PDF)
  - `SUP-07` Trust Center Security and Privacy Questionnaire Responses FY26 — 6 pages of long-table content (PDF)
  - `COM-03` DocuSama Product Catalog Plans Features and SKU Pricing 2026 — 9 pages of long-table content (PDF)
  - `OPS-02` Quarterly Identity Access Review Q1 2026 — 8 pages of long-table content (PDF)

Plus: a 620-row balanced general-ledger CSV (FIN-03), a 900-row API metering
export (ENG-06), a 750-ticket support export (SUP-01), a 340-asset register
with depreciation formulas (OPS-01), a 240-opportunity pipeline with weighted
forecast formulas (COM-02), and a budget workbook whose totals, scenarios,
and cash roll-forward are live Excel formulas (FIN-01).

Image-only (scanned) pages — OCR/vision test surface:

  - `POL-02` Information Security and Acceptable Use Policy — scanned pages 7, 8
  - `FIN-02` Q1 FY26 Financial Statements and Board Finance Pack — scanned pages 27
  - `ENG-08` External Penetration Test Report Summary 2026 Q1 — scanned pages 7

PNG-only documents (dense, text-bearing images): POL-10 organization chart,
AI-05 pipeline diagram, OPS-04 helpdesk dashboard, OPS-05 scanned signed
purchase order.

## Corpus shape

- 56 unique documents: 12 Global + 44 across 6 workspaces (see `WORKSPACES.md`).
- PDF documents total 0 pages. Lengths are realistic and varied
  (6–30 pages/slides for paginated formats; spreadsheets/CSVs sized to their data).
- Cross-document consistency is deliberate: the same customers, vendors,
  employees, GL accounts, and FY26 figures recur in realistic roles (payroll
  salaries sit inside the POL-07 pay bands; FIN-02 statements tie to FIN-03
  ledger accounts; COM-02 pipeline feeds FIN-06 billing expectations).

## Fictional company facts

Asterline Systems is a 420-person B2B SaaS company headquartered in Seattle,
with Austin and Toronto hubs. Its product, DocuSama, supports document ingestion,
extraction, tenant-scoped retrieval, citations, and enterprise integrations.
The operating details are deliberately consistent across the corpus: a
Next.js frontend, FastAPI backend, independent ingestion worker, PostgreSQL
with pgvector, and private R2 object storage. Customer content is treated as
Restricted. The company-scale and financial targets are synthetic FY26
planning assumptions.

## Using the corpus

Import each file once into its filing folder's scope: `01_Global/` as global
documents, each `02_Workspaces/<workspace>/` folder into the matching
workspace. `manifest.csv` gives per-file format, extent, hash, and scanned
pages; `corpus_structure.json` is the machine-readable filing map;
`WORKSPACES.md` is the human catalogue. `generate_corpus.py` recreates the
corpus deterministically (per-document seeded data) and validates it.
