# Asterline Corpus — Global and Workspace Catalogue

Filing map for the 50-document Asterline corpus under DocuSama's scope
contract (`backend/services/conversation_scope.py`):

| Filing | DocuSama fields | Who can retrieve it |
|---|---|---|
| **Global** (`01_Global/`) | `scope=global`, `workspaceId=NULL` | Every organization member — in global chat and inside every workspace |
| **Workspace** (`02_Workspaces/<workspace>/`) | `scope=workspace`, `workspaceId=<workspace>` | Members of that workspace only (global documents remain visible alongside) |

A document is filed Global only when it (1) sets rules/reference for the
whole company rather than one department, (2) is expected to be followed
or consulted by every employee, and (3) contains no department-confidential
operating detail. Everything else belongs to the owning team's workspace.
Customer-facing or public does **not** by itself make a document Global:
owner-controlled product/commercial documents stay in their workspace.

## Global — 14 documents (`01_Global/`)

Company-wide policies and company-wide standards/reference. Import these
once as global documents; do not copy them into each workspace.

| Code | Title | Owner |
|---|---|---|
| `POL-01` | Code of Conduct and Workplace Ethics | Chief People Officer |
| `POL-02` | Information Security and Acceptable Use | Chief Information Security Officer |
| `POL-03` | Privacy, Data Classification, and Personal Data Handling | Privacy Officer |
| `POL-04` | Records Retention, Legal Hold, and Defensible Deletion | General Counsel |
| `POL-05` | Workplace Safety, Facilities, and Emergency Readiness | Director of Workplace Operations |
| `POL-06` | Enterprise Risk Management and Internal Controls | Chief Financial Officer and Risk Council |
| `POL-07` | Third-Party Risk and External Service Approval | Chief Procurement Officer |
| `POL-08` | People Operations, Leave, and Flexible Work | Chief People Officer |
| `POL-09` | Business Continuity and Enterprise Recovery | Chief Operating Officer |
| `POL-10` | Speak-Up, Investigations, and Non-Retaliation | General Counsel and Chief People Officer |
| `MISC-05` | Brand Voice, Editorial Standards, and Claims Review | Chief Marketing Officer |
| `MISC-06` | Corporate Strategy, Objectives, and Operating Metrics | Chief Executive Officer |
| `MISC-09` | Board Governance, Decisions, and Delegated Authority | Corporate Secretary |
| `MISC-10` | Enterprise Glossary, Acronyms, and Knowledge Map | Knowledge Management Lead |

## Workspace: Finance and Accounting — 10 documents (`02_Workspaces/Finance_and_Accounting/`)

- **Owning teams:** Controller organization, Treasury, Revenue Operations, Tax, Payroll, Finance Operations
- **Purpose:** Month-end close, accounting and revenue recognition, budgeting/forecasting, treasury, payables, billing/receivables, tax, payroll/equity accounting, expenses, and financial-reporting/audit control evidence. Department procedures and control evidence — not company policy (company-wide control expectations live in Global).
- **Membership guidance:** Finance staff and explicitly granted auditors/approvers only.

| Code | Title | Owner |
|---|---|---|
| `FIN-01` | Finance Operating Manual and Month-End Close | Controller |
| `FIN-02` | Corporate Accounting and Revenue Recognition | Technical Accounting Manager |
| `FIN-03` | Annual Budget, Rolling Forecast, and Scenario Planning | VP Finance and Business Partners |
| `FIN-04` | Treasury, Liquidity, and Bank Account Controls | Treasurer |
| `FIN-05` | Accounts Payable, Vendor Master, and Payment Runs | Accounts Payable Manager |
| `FIN-06` | Billing, Accounts Receivable, Credit, and Collections | Director of Revenue Operations |
| `FIN-07` | Tax Operations and Regulatory Filing Calendar | Head of Tax |
| `FIN-08` | Payroll, Equity, and Benefits Accounting | Payroll Director and Controller |
| `FIN-09` | Employee Expenses, Travel, and Corporate Cards | Finance Operations Manager |
| `FIN-10` | Financial Reporting, Audit, and Control Evidence | Corporate Controller |

## Workspace: Product and Platform Engineering — 9 documents (`02_Workspaces/Product_and_Platform_Engineering/`)

- **Owning teams:** VP Engineering organization: Backend Platform, Document Platform, Database Reliability, Storage Platform, application/backend security, Developer Relations, Data Governance
- **Purpose:** Product architecture and system boundaries, upload/versioning/tenant ownership, ingestion queue/leases/idempotency, malware scanning and file validation, multi-tenant API authorization, PostgreSQL/pgvector data contracts, object storage/encryption/lifecycle, the public API reference, and the operational data dictionary.
- **Membership guidance:** Engineering and data-platform staff.

| Code | Title | Owner |
|---|---|---|
| `ENG-01` | DocuSama Product Architecture and System Boundaries | VP Engineering |
| `ENG-02` | Document Upload, Versioning, and Tenant Ownership | Backend Platform Lead |
| `ENG-03` | Ingestion Queue, Leases, Retries, and Idempotency | Document Platform Lead |
| `ENG-04` | Malware Scanning and File Validation | Application Security Lead |
| `ENG-06` | Multi-Tenant API Authorization and Security Boundaries | Backend Security Lead |
| `ENG-07` | PostgreSQL, pgvector, and Data Contract Operations | Database Reliability Lead |
| `ENG-08` | Object Storage, Encryption, and Document Lifecycle | Storage Platform Lead |
| `MISC-02` | Public API and Integration Reference | Developer Relations Lead |
| `MISC-07` | Operational Data Dictionary and Benchmark Dataset | Data Governance Lead |

## Workspace: Document Intelligence and AI — 3 documents (`02_Workspaces/Document_Intelligence_and_AI/`)

- **Owning teams:** Document Intelligence, Applied AI, and AI Platform leads
- **Purpose:** Docling extraction/OCR/visual fallback, retrieval/ranking/citation integrity, and agentic RAG/tool-use/answer guardrails. Extraction- and model-quality material, kept separate from platform infrastructure.
- **Membership guidance:** Document intelligence and applied-AI staff.

| Code | Title | Owner |
|---|---|---|
| `ENG-05` | Docling Extraction, OCR, and Visual Fallback | Document Intelligence Lead |
| `ENG-09` | Retrieval, Ranking, and Citation Integrity | Applied AI Lead |
| `ENG-10` | Agentic RAG, Tool Use, and Answer Guardrails | AI Platform Lead |

## Workspace: Customer Support and Success — 4 documents (`02_Workspaces/Customer_Support_and_Success/`)

- **Owning teams:** VP Customer Experience, VP Customer Success, Support Engineering, Trust Operations
- **Purpose:** Support intake and case ownership, customer success/adoption/renewal health, trust-center customer assurance and audit requests, and support escalation/safe diagnostics. Customer-handling procedures.
- **Membership guidance:** Support, customer-success, and trust-operations staff.

| Code | Title | Owner |
|---|---|---|
| `OPS-01` | Customer Support Intake and Case Ownership | VP Customer Experience |
| `OPS-03` | Customer Success, Adoption, and Renewal Health | VP Customer Success |
| `OPS-08` | Trust Center, Customer Assurance, and Audit Requests | Trust Operations Lead |
| `OPS-10` | Support Escalation, Troubleshooting, and Safe Diagnostics | Support Engineering Manager |

## Workspace: Customer Implementation and Commercial — 5 documents (`02_Workspaces/Customer_Implementation_and_Commercial/`)

- **Owning teams:** Implementation, Product organization, Product Marketing, Revenue Operations/Deal Desk, Customer Education
- **Purpose:** Customer onboarding/implementation, product catalog/plans/service commitments, customer segments/use cases/fit criteria, customer contracting/order forms/deal desk, and customer enablement/administrator training. Commercial terms material.
- **Membership guidance:** Implementation, product, marketing, revenue-operations, and education staff, plus named deal approvers.

| Code | Title | Owner |
|---|---|---|
| `OPS-02` | Customer Onboarding and Implementation | Director of Implementation |
| `MISC-01` | DocuSama Product Catalog, Plans, and Service Commitments | Chief Product Officer |
| `MISC-03` | Customer Segments, Use Cases, and Fit Criteria | Product Marketing Director |
| `MISC-04` | Customer Contracting, Order Forms, and Deal Desk | General Counsel and Revenue Operations |
| `MISC-08` | Customer Enablement and Administrator Training | Customer Education Lead |

## Workspace: IT, Workplace and Operations — 5 documents (`02_Workspaces/IT_Workplace_and_Operations/`)

- **Owning teams:** IT Operations, IT Asset Management, Workplace Operations, Incident Management, Document Operations
- **Purpose:** Internal IT helpdesk and identity lifecycle, hardware/software asset inventory, workplace administration/travel/visitor management, incident command and customer communications, and document-processing operations/queue recovery. Internal operations runbooks.
- **Membership guidance:** IT, workplace, incident-management, and document-operations staff.

| Code | Title | Owner |
|---|---|---|
| `OPS-04` | Incident Command, Severity, and Customer Communications | Incident Management Director |
| `OPS-05` | Internal IT Helpdesk and Identity Lifecycle | IT Operations Manager |
| `OPS-06` | Workplace Administration, Travel, and Visitor Management | Workplace Operations Manager |
| `OPS-07` | Document Processing Operations and Queue Recovery | Document Operations Manager |
| `OPS-09` | Hardware, Software, and Configuration Asset Inventory | IT Asset Manager |

## Borderline calls (deliberate, reviewable)

- **MISC-05 Brand Voice** is Global: CMO-owned editorial/claims standards constrain any employee who publishes customer-facing material, and contain no confidential detail.
- **MISC-06 Corporate Strategy** is Global: company objectives apply to every team and are reported company-wide.
- **MISC-09 Board Governance** is Global: the document is the delegated-authority *framework* every employee needs before committing resources — not board minutes/materials, which the document itself keeps in the restricted board portal.
- **MISC-10 Enterprise Glossary** is Global: canonical terminology for all functions.
- **MISC-01 Product Catalog** and **MISC-02 Public API** are *not* Global despite being customer/developer-facing: they are owner-controlled, versioned commercial/developer commitments, so they live in their owning workspaces (Commercial; Platform Engineering).
- **MISC-07 Operational Data Dictionary** is *not* Global: field-level operational detail for data producers/consumers, filed with Platform Engineering data contracts (ENG-07).
- **ENG-04 Malware Scanning** is filed in Product and Platform Engineering (an upload-boundary security control, paired with ENG-06), not in Document Intelligence (extraction/model quality) and not Global (an operating control specification).
- **OPS-04 Incident Command** is filed in IT, Workplace and Operations: it is the responders' playbook. The all-employee continuity expectations are POL-09, filed Global.
- **OPS-07 Document Processing Operations** is filed in IT, Workplace and Operations: an on-call operations procedure. The system design it operates is ENG-03 in Product and Platform Engineering.
- **OPS-08 Trust Center** is filed in Customer Support and Success: it is the customer-assurance desk's handling procedure; the commitments it cites remain governed by Global POL-02/POL-03.

## Cross-workspace references

`related_documents` in `manifest.csv` are informational cross-references by
document code. Retrieval scope is unchanged by a reference: a workspace
conversation sees its own workspace's documents plus Global documents, so a
reference to another workspace's document is reachable only by members of
that workspace (or when the controlling policy is itself Global). Review
references before seeding conversations that must answer across workspaces.

Machine-readable equivalent: `corpus_structure.json`. Per-document paths,
companions, and scanned pages: `manifest.csv`.
