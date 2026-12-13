# Asterline Systems DocuSama Knowledge Corpus

This is a **fictional, synthetic company corpus** created for document-search,
OCR, retrieval, citation, and cross-document evaluation. Asterline Systems,
Inc. and every policy, employee role, customer, figure, threshold, contract,
and scenario here are invented. The material is not legal, tax, accounting,
security, or HR advice and is not an actual company policy.

## Filing structure: Global and Workspaces

Files are filed by DocuSama tenancy — who may retrieve the document — not by
subject. This mirrors the scope contract enforced by the application
(`scope=global` with a null workspace is visible to every organization member;
a workspace document is visible only inside its own workspace):

- **`01_Global/` — Global (14 documents).** Company-wide
  policies and company-wide standards/reference. Import once as global
  documents (`scope=global`, no workspace). They answer in global chat and in
  every workspace. A document is Global only if it binds/helps the whole
  company, every employee is expected to follow or consult it, and it holds
  no department-confidential operating detail:
  - `POL-01` Code of Conduct and Workplace Ethics
  - `POL-02` Information Security and Acceptable Use
  - `POL-03` Privacy, Data Classification, and Personal Data Handling
  - `POL-04` Records Retention, Legal Hold, and Defensible Deletion
  - `POL-05` Workplace Safety, Facilities, and Emergency Readiness
  - `POL-06` Enterprise Risk Management and Internal Controls
  - `POL-07` Third-Party Risk and External Service Approval
  - `POL-08` People Operations, Leave, and Flexible Work
  - `POL-09` Business Continuity and Enterprise Recovery
  - `POL-10` Speak-Up, Investigations, and Non-Retaliation
  - `MISC-05` Brand Voice, Editorial Standards, and Claims Review
  - `MISC-06` Corporate Strategy, Objectives, and Operating Metrics
  - `MISC-09` Board Governance, Decisions, and Delegated Authority
  - `MISC-10` Enterprise Glossary, Acronyms, and Knowledge Map
- **`02_Workspaces/` — Workspaces (36 documents in 6 workspaces).**
  Department-owned procedures, runbooks, and control evidence. Create one
  workspace per folder, import the folder's canonical PDFs into it
  (`scope=workspace`, that workspace), and grant membership per
  `WORKSPACES.md`:
  - **Finance and Accounting** (`02_Workspaces/Finance_and_Accounting/`): 10 documents — FIN-01, FIN-02, FIN-03, FIN-04, FIN-05, FIN-06, FIN-07, FIN-08, FIN-09, FIN-10
  - **Product and Platform Engineering** (`02_Workspaces/Product_and_Platform_Engineering/`): 9 documents — ENG-01, ENG-02, ENG-03, ENG-04, ENG-06, ENG-07, ENG-08, MISC-02, MISC-07
  - **Document Intelligence and AI** (`02_Workspaces/Document_Intelligence_and_AI/`): 3 documents — ENG-05, ENG-09, ENG-10
  - **Customer Support and Success** (`02_Workspaces/Customer_Support_and_Success/`): 4 documents — OPS-01, OPS-03, OPS-08, OPS-10
  - **Customer Implementation and Commercial** (`02_Workspaces/Customer_Implementation_and_Commercial/`): 5 documents — OPS-02, MISC-01, MISC-03, MISC-04, MISC-08
  - **IT, Workplace and Operations** (`02_Workspaces/IT_Workplace_and_Operations/`): 5 documents — OPS-04, OPS-05, OPS-06, OPS-07, OPS-09

`WORKSPACES.md` is the catalogue (owning teams, purpose, membership guidance,
full document lists, and the deliberate borderline calls);
`corpus_structure.json` is the machine-readable equivalent for seeders.
Customer-facing/public does not by itself make a document Global: the product
catalog (MISC-01) and public API reference (MISC-02) are owner-controlled and
stay in their workspaces. References (`related_documents`) that point into
another workspace are informational only — retrieval never crosses a
workspace boundary except to Global documents.

## Corpus shape

- 50 logical documents: 14 Global + 36 across 6 workspaces.
- The original coverage balance is retained in document content as five
  workstreams, with ten documents in each (see the `workstream` column of
  `manifest.csv`); filing above is independent of coverage. The original
  functional grouping is likewise retained as the `functional_category`
  column for provenance.
  - Company-wide policy and governance coverage: 10 documents
  - Finance department coverage: 10 documents
  - Software engineering and DocuSama coverage: 10 documents
  - Customer support, administration, and operations coverage: 10 documents
  - Other company functions and reference material: 10 documents
- Each logical document has a canonical PDF with 30 numbered pages: at least
  1,500 PDF pages total.
- Selected documents also have editable DOCX, 30-slide PPTX, structured CSV,
  and/or PNG process-diagram companions, filed beside their canonical PDF.
  These companions are alternate views or structured supplements, **not
  additional logical documents**.
- Some canonical PDFs contain image-only scanned pages, listed in `manifest.csv`;
  other pages in those PDFs remain searchable.
- Each page includes a scoped procedure, control/evidence requirements,
  thresholds, a scenario, exceptions, and cross-references. Tables and
  structured control rows recur across the full page set.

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

Use the canonical PDFs as the one-per-document retrieval corpus, filed as
above: `01_Global/` as global documents, each `02_Workspaces/<workspace>/`
folder into the matching workspace. Importing both a PDF and its editable
companion will duplicate content. Use DOCX/PPTX/CSV/PNG companions when
testing native-format extraction or structured-data handling.
`manifest.csv` maps each logical document to its scope, workspace, canonical
PDF, and companions. `generate_corpus.py` recreates the files and this
structure deterministically; its `GLOBAL_CODES` / `WORKSPACE_BY_CODE` mapping
is the single source of truth for filing.
