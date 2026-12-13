# Support Escalation Playbook and Response Macros

> SUP-05 | Owner: Support Engineering Manager | Effective 2026-04-15 | Asterline Systems, Inc. (synthetic corpus)

## Support escalation playbook and response macros

For support engineers handling customer cases. One accountable case owner per case, always — even when engineering does the technical work. Start every case by verifying the requester through the authenticated account or a known admin contact; never disclose status or change access to an unverified requester.

### Severity matrix

**Severity, targets, and ownership**

|Severity|Definition|First response|Update cadence|Owner|
|---|---|---|---|---|
|P1 — Critical|Service down or data integrity at risk; many customers affected|15 min|30 min updates|Incident Commander + VP Eng + Trust Ops|
|P2 — Major|Core workflow degraded for a tenant; workaround exists|1 hour|Hourly until workaround confirmed|Support Engineering Manager|
|P3 — Normal|Single tenant affected; no workaround needed urgently|1 business day|Daily until resolved|Case owner|
|P4 — Low / request|Question, enhancement, how-to|2 business days|On resolution|Case owner|

### Intake checklist (every case)

- Account + plan + verified requester role. Document IDs and page numbers from the customer — never ask for the file by email.
- Impact: users affected, workflow blocked, workaround exists?, data integrity involved?
- Evidence collected safely: request IDs, timestamps, sanitized logs. Raw customer content only via the approved secure workflow (POL-03).
- Next customer update time committed and written in the case before first response ends.

### Escalation to engineering (handoff standard)

An escalation without a reproducer is a bounce waiting to happen. Minimum handoff: customer + plan, request/document IDs, exact observed vs expected, steps already tried, sanitized evidence links, impact statement, and the customer update promised. Target (measured monthly): 80% of escalations accepted first time.

### Macro: first response (P2/P3)

"Thanks for the report — I'm [name], your case owner. I've reproduced the issue scope as: [one-line impact]. Next step: [action] by [time]. I'll update you by [time] even if there's no news. Reference: [case ID]." Keep it under 120 words; no internal jargon; never promise a fix date engineering has not committed.

### Macro: workaround offer

"Workaround available now: [steps]. This avoids the issue while we fix the root cause; it does not change your data. If it doesn't work on your tenant, tell me which step breaks and I'll escalate immediately." Always verify the workaround was actually applied and effective before marking the customer updated.

### Macro: escalation heads-up

"I've escalated this to our engineering team with [owner] accountable. They have: the request IDs, the sample documents (via secure transfer), and the impact as you described it. Next update from me within [window]. You don't need to re-send anything."

### Macro: resolution and verification

"This is fixed in [version/environment]. Please verify: [customer-executable check]. If it recurs, reply here and it reopens at the same severity with full history retained." Close only on customer confirmation or 5 business days of silence after a verified fix notice — and say which path you took.

### Prohibited practices

- Asking customers to disable tenant isolation, antivirus, or security controls to reproduce a bug.
- Requesting passwords, secrets, or Restricted documents through email/chat.
- Speculating on root cause or recovery times before the Incident Commander validates them.
- Closing multi-reporter patterns as duplicates without linking them for trend analysis (SUP-01).

### Quality checks

Support leadership samples 5% of closed cases monthly for safe handling, tone, evidence completeness, and outcome verification; QA scorecards are in SUP-01's ticket fields. Repeat-incident reviews feed the troubleshooting library and product defects weekly.

### Macro: P1 holding response (use verbatim structure)

"We're aware of an issue affecting [scope] since [time]. Your data is [verified statement]. The team is actively working it; next update by [time, ≤30 min]. Case reference [ID]. If your impact changes, reply here — the case owner stays with you throughout." P1 holding messages are sent by the Incident Commander, not improvised by the case owner.

### Internal escalation note template

- Impact: tenants/users affected, workflow blocked, workaround state.
- Evidence: request IDs, timestamps (PT), sanitized log links, document IDs and version IDs.
- Tried: steps already attempted with results (including 'none — needs engineering eyes').
- Ask: specific decision or investigation needed, plus the customer update time promised.

### After-hours and weekend coverage

P1/P2 coverage is 24×7 via the on-call rota; P3 first response targets apply to business hours as defined in the severity matrix, with the portal auto-reply stating the next business-day response time explicitly — an auto-reply that hides the clock is a defect. Weekend P3s that become customer-blocking mid-weekend are re-triaged to P2 by the on-call lead without requiring the customer to re-report.

_Owner: Support Engineering Manager. Reviewed 2026-04-01. Macros versioned in the support KB; this document is their controlled copy._
