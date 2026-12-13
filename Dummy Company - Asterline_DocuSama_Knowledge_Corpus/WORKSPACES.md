# Asterline Corpus — Global and Workspace Catalogue (v2: unique documents)

56 unique logical documents — one file each, all formats DocuSama ingests
(PDF, DOCX, PPTX, XLSX, CSV, PNG, HTML, MD, TXT). No file duplicates another's
content. Filing mirrors `backend/services/conversation_scope.py`: Global =
`scope=global`, `workspaceId=NULL` (every member, every workspace); Workspace =
`scope=workspace`, `workspaceId=<workspace>` (members of that workspace only).

## Global (`01_Global`) — 12 documents

| Code | Title | Format | Extent | Owner |
|---|---|---|---|---|
| `POL-01` | Employee Code of Conduct and Ethics Handbook | DOCX | 3 tables, 38 paragraphs | Chief People Officer |
| `POL-02` | Information Security and Acceptable Use Policy | PDF | 8 pages | Chief Information Security Officer |
| `POL-03` | Privacy, Data Classification and Records Retention Schedule | PDF | 9 pages | Privacy Officer and General Counsel |
| `POL-04` | Corporate Strategy and FY26 Operating Plan | PPTX | 11 slides | Chief Executive Officer |
| `POL-05` | Board Governance and Delegated Authority Matrix | PDF | 8 pages | Corporate Secretary |
| `POL-06` | Enterprise Glossary and Acronyms | HTML | 14088 chars | Knowledge Management Lead |
| `POL-07` | FY26 Compensation Bands and Benefits Costs | XLSX | 5 sheets, 222 formulas | Chief People Officer |
| `POL-08` | Business Continuity and Disaster Recovery Plan | PDF | 7 pages | Chief Operating Officer |
| `POL-09` | All-Employee IT and Workplace Quick Guide | MD | 82 lines | IT Operations Manager |
| `POL-10` | Organization Chart and Headcount by Function FY26 | PNG | 2600×1800 px image | Chief People Officer |
| `POL-11` | Company Announcements Archive 2024-2026 | TXT | 195 lines | Chief of Staff |
| `POL-12` | Office Locations Facilities and Emergency Contacts Directory | CSV | 42 data rows | Director of Workplace Operations |

## Workspace: Finance and Accounting (`02_Workspaces/Finance_and_Accounting`)

- **Owning teams:** Controller organization, Treasury, Revenue Operations, Tax, Payroll, Finance Operations
- **Purpose:** Budget model, financial statements, general ledger, payables, treasury reconciliations, billing/collections, tax calendar, payroll register, and expense audit evidence.
- **Membership guidance:** Finance staff and explicitly granted auditors/approvers only.

## Finance and Accounting (`02_Workspaces/Finance_and_Accounting`) — 9 documents

| Code | Title | Format | Extent | Owner |
|---|---|---|---|---|
| `FIN-01` | FY26 Annual Budget Model and Monthly Forecast | XLSX | 8 sheets, 185 formulas | VP Finance and Business Partners |
| `FIN-02` | Q1 FY26 Financial Statements and Board Finance Pack | PDF | 27 pages | Corporate Controller |
| `FIN-03` | General Ledger Journal Extract January to March 2026 | CSV | 620 data rows | Controller |
| `FIN-04` | Accounts Payable Aging and Vendor Master | XLSX | 5 sheets, 366 formulas | Accounts Payable Manager |
| `FIN-05` | Treasury Bank Reconciliation Report March 2026 | DOCX | 3 tables, 25 paragraphs | Treasurer |
| `FIN-06` | Billing Receivables and Collections Review Q1 FY26 | PPTX | 11 slides | Director of Revenue Operations |
| `FIN-07` | Tax Filing Calendar and Entity Register 2026 | DOCX | 2 tables, 24 paragraphs | Head of Tax |
| `FIN-08` | Payroll Register April 2026 Pay Cycle | XLSX | 4 sheets, 722 formulas | Payroll Director |
| `FIN-09` | Expense and Corporate Card Policy Exceptions Audit | PDF | 10 pages | Finance Operations Manager |

## Workspace: Product and Platform Engineering (`02_Workspaces/Product_and_Platform_Engineering`)

- **Owning teams:** VP Engineering organization: Backend Platform, Document Platform, Database Reliability, Storage Platform, application/backend security, Developer Relations
- **Purpose:** System architecture, public API reference, incident postmortems, database capacity planning, release notes, usage metering, roadmap, penetration-test findings, data dictionary, and on-call runbooks.
- **Membership guidance:** Engineering and data-platform staff.

## Product and Platform Engineering (`02_Workspaces/Product_and_Platform_Engineering`) — 10 documents

| Code | Title | Format | Extent | Owner |
|---|---|---|---|---|
| `ENG-01` | DocuSama System Architecture and Data Flow Design | PDF | 7 pages | VP Engineering |
| `ENG-02` | DocuSama Public API Reference v2.4 | MD | 175 lines | Developer Relations Lead |
| `ENG-03` | Incident Postmortem INC-2026-0314 Ingestion Queue Stall | DOCX | 2 tables, 31 paragraphs | Document Platform Lead |
| `ENG-04` | PostgreSQL Capacity Plan and Sharding Triggers FY26 | PDF | 7 pages | Database Reliability Lead |
| `ENG-05` | Release Notes 2026.1 to 2026.6 | HTML | 6560 chars | Head of Product Operations |
| `ENG-06` | Customer API Usage Metering Export March 2026 | CSV | 900 data rows | Backend Platform Lead |
| `ENG-07` | Product Roadmap Review and Commitments H2 FY26 | PPTX | 8 slides | Chief Product Officer |
| `ENG-08` | External Penetration Test Report Summary 2026 Q1 | PDF | 7 pages | Application Security Lead |
| `ENG-09` | Operational Data Dictionary Core Entities v3 | XLSX | 4 sheets, 0 formulas | Data Governance Lead |
| `ENG-10` | On-Call Runbook Ingestion Queue Recovery | MD | 76 lines | Document Operations Manager |

## Workspace: Document Intelligence and AI (`02_Workspaces/Document_Intelligence_and_AI`)

- **Owning teams:** Document Intelligence, Applied AI, and AI Platform leads
- **Purpose:** Extraction quality evaluation, retrieval benchmarks, RAG guardrail policy, OCR/vision cost analysis, pipeline architecture, and the model/prompt registry.
- **Membership guidance:** Document intelligence and applied-AI staff.

## Document Intelligence and AI (`02_Workspaces/Document_Intelligence_and_AI`) — 6 documents

| Code | Title | Format | Extent | Owner |
|---|---|---|---|---|
| `AI-01` | Extraction Quality Evaluation Report 2026 Q1 | PDF | 7 pages | Document Intelligence Lead |
| `AI-02` | Retrieval Benchmark Results and Model Comparison | XLSX | 6 sheets, 23 formulas | Applied AI Lead |
| `AI-03` | Agentic RAG Guardrails Tool Policy and Red Team Cases | DOCX | 3 tables, 28 paragraphs | AI Platform Lead |
| `AI-04` | OCR and Vision Model Cost and Quality Analysis | PPTX | 8 slides | Document Intelligence Lead |
| `AI-05` | Document Intelligence Pipeline Architecture Diagram | PNG | 2600×1650 px image | Document Intelligence Lead |
| `AI-06` | Model and Prompt Registry FY26 | CSV | 85 data rows | AI Platform Lead |

## Workspace: Customer Support and Success (`02_Workspaces/Customer_Support_and_Success`)

- **Owning teams:** VP Customer Experience, VP Customer Success, Support Engineering, Trust Operations
- **Purpose:** Support ticket history, customer health and renewal risk, incident communications, voice-of-customer synthesis, escalation playbook, QBR materials, and trust-center questionnaire responses.
- **Membership guidance:** Support, customer-success, and trust-operations staff.

## Customer Support and Success (`02_Workspaces/Customer_Support_and_Success`) — 7 documents

| Code | Title | Format | Extent | Owner |
|---|---|---|---|---|
| `SUP-01` | Support Ticket Export 2026 Q1 Closed Tickets | CSV | 750 data rows | VP Customer Experience |
| `SUP-02` | Customer Health Scores and Renewal Risk Register | XLSX | 3 sheets, 448 formulas | VP Customer Success |
| `SUP-03` | Incident INC-2026-0419 Customer Communication Record | HTML | 4974 chars | Incident Management Director |
| `SUP-04` | Voice of Customer Interview Synthesis March 2026 | DOCX | 2 tables, 34 paragraphs | VP Customer Experience |
| `SUP-05` | Support Escalation Playbook and Response Macros | MD | 74 lines | Support Engineering Manager |
| `SUP-06` | Enterprise Customer QBR Deck Template and Q1 Reviews | PPTX | 8 slides | VP Customer Success |
| `SUP-07` | Trust Center Security and Privacy Questionnaire Responses FY26 | PDF | 7 pages | Trust Operations Lead |

## Workspace: Customer Implementation and Commercial (`02_Workspaces/Customer_Implementation_and_Commercial`)

- **Owning teams:** Implementation, Product organization, Product Marketing, Revenue Operations/Deal Desk, Customer Education
- **Purpose:** Master services agreement template, sales pipeline and forecast, product catalog and pricing, onboarding plans, win/loss analysis, partner directory, and administrator training records.
- **Membership guidance:** Implementation, product, marketing, revenue-operations, and education staff, plus named deal approvers.

## Customer Implementation and Commercial (`02_Workspaces/Customer_Implementation_and_Commercial`) — 7 documents

| Code | Title | Format | Extent | Owner |
|---|---|---|---|---|
| `COM-01` | Master Services Agreement Template with Schedules | DOCX | 3 tables, 42 paragraphs | General Counsel |
| `COM-02` | FY26 Sales Pipeline Coverage and Forecast | XLSX | 5 sheets, 282 formulas | Revenue Operations Manager |
| `COM-03` | DocuSama Product Catalog Plans Features and SKU Pricing 2026 | PDF | 8 pages | Chief Product Officer |
| `COM-04` | Customer Onboarding Plans Portal Export April 2026 | HTML | 5234 chars | Director of Implementation |
| `COM-05` | Win Loss Analysis and Competitive Deal Review H1 FY26 | PPTX | 8 slides | Product Marketing Director |
| `COM-06` | Partner and Reseller Directory 2026 | CSV | 140 data rows | Head of Partnerships |
| `COM-07` | Administrator Training Curriculum and Completion Tracker | XLSX | 4 sheets, 784 formulas | Customer Education Lead |

## Workspace: IT, Workplace and Operations (`02_Workspaces/IT_Workplace_and_Operations`)

- **Owning teams:** IT Operations, IT Asset Management, Workplace Operations, Procurement Operations
- **Purpose:** IT asset register, quarterly identity access review, facilities access logs, helpdesk operations dashboard, and signed procurement forms.
- **Membership guidance:** IT, workplace, and procurement-operations staff.

## IT, Workplace and Operations (`02_Workspaces/IT_Workplace_and_Operations`) — 5 documents

| Code | Title | Format | Extent | Owner |
|---|---|---|---|---|
| `OPS-01` | IT Asset Register and Lifecycle Schedule 2026 | XLSX | 4 sheets, 733 formulas | IT Asset Manager |
| `OPS-02` | Quarterly Identity Access Review Q1 2026 | PDF | 8 pages | IT Operations Manager |
| `OPS-03` | Facilities Access and Visitor Log Extract March 2026 | TXT | 177 lines | Workplace Operations Manager |
| `OPS-04` | IT Helpdesk Operations Dashboard March 2026 | PNG | 2716×1827 px image | IT Operations Manager |
| `OPS-05` | Signed Purchase Order PO-2026-0417 Receiving Form | PNG | 2000×2600 px image | Accounts Payable Manager |

Machine-readable equivalent: `corpus_structure.json`. Per-file paths, hashes,
extents and scanned pages: `manifest.csv`. Generator: `generate_corpus.py`.
