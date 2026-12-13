# On-Call Runbook Ingestion Queue Recovery

> ENG-10 | Owner: Document Operations Manager | Effective 2026-04-15 | Asterline Systems, Inc. (synthetic corpus)

## On-call runbook: ingestion queue recovery

For the document-operations on-call. Read §1 first under pressure. Golden rules: never bypass malware verdicts or tenant ownership to 'clear the queue'; never hand-mark a version available; never reset retry counters on a permanently malformed file. If in doubt, stabilize and escalate — a slower queue beats a corrupt index.

### 1. First five minutes

- Confirm scope: global vs tenant-specific? Check queue age by stage and tenant tier on the ops dashboard; declare severity per SUP-05 matrix.
- Check the three vital signs: lease-expiry rate by stage, provider p95 (gateway), worker saturation. Note which is abnormal — that picks your section below.
- Post the first customer/internal update within 30 minutes of a P1 declaration (template in SUP-05). Silence is the worst status.

### 2. Diagnose by symptom

**Symptom → likely cause → first action**

|Symptom|Likely cause|First action|Owner|
|---|---|---|---|
|Queue age rising, workers healthy|Downstream provider slow (OCR/embedding)|Check provider p95 in gateway dashboard; pause non-urgent backfill|Document Ops on-call|
|Queue age rising, leases expiring|Lease TTL/config mismatch (see INC-2026-0314)|Compare worker TTL vs heartbeat writer (AI-05 check); do NOT just raise retries|Backend Platform Lead|
|One tenant dominating queue|Backfill without priority lane|Fence priority lanes; throttle tenant batch|Document Ops|
|Stage failing with same error|Poison document or provider schema drift|Quarantine after attempt 3 if same failure class; preserve checksum + error code|Document Platform|
|Chunks written, version not available|Reconciliation mismatch (stage outputs incomplete)|Run version reconciliation job; do not hand-mark available|DB Reliability|
|Zero-page extraction surging|Scanned-only tenant corpus or parser regression|Check text-density routing (AI-01 thresholds); sample pages|Document Intelligence|

### 3. Lease and TTL checks (do these before touching retries)

- Worker startup banner shows TTL source + heartbeat writer version — compare against the deploy manifest for the current release (AI-05 action, ENG-03).
- If TTLs mismatch: stop claiming new leases, roll back the divergent side (prefer worker rollback), verify expiry rate returns to baseline for 10 minutes, then resume.
- Expired-but-healthy leases reclaim automatically; do not force-complete stages whose outputs were not durably written.

### 4. Provider degradation playbook

- OCR/vision slow: routing falls back toward native-text extraction with quality flags (AI-01); pause non-urgent backfill first, interactive uploads last.
- Embedding provider errors 5xx: retries with bounded backoff (max 5) per ENG-02 guidance; if sustained > 15 min, fail ingestion stage to 'waiting_provider' rather than burning attempts.
- LLM gateway saturated: generation deadlines govern (120s); shed non-interactive summarization jobs before interactive chat.

### 5. Poison documents and quarantine

After 3 identical failure-class attempts on the same version+stage, quarantine the document with checksum, error code, and parser version. Quarantined items are reviewed daily; a quarantine spike (>50/hour) is itself an incident (possible parser regression or tenant corpus change — check AI-01 routing thresholds before blaming tenants).

### 6. Recovery verification (mandatory before 'resolved')

- Sample 50 affected versions end to end: checksum → extraction text → chunks → embeddings → retrieval returns the version with valid citations.
- Reconcile counts: queued = processed + quarantined + still-pending, with zero unexplained.
- Queue age back under 20 minutes for 30 consecutive minutes; lease-expiry rate at baseline.
- Customer update #status-resolution issued only after the above — the Incident Commander signs recovery (POL-08).

### 7. Escalation

**Escalation path**

|Timebox|Escalate to|Trigger|
|---|---|---|
|15 min|Document Platform Lead|Lease/config anomaly or priority fencing needed|
|30 min|Incident Commander + VP Engineering|P1 criteria met or rollback decision needed|
|60 min|Executive sponsor + Trust Operations|Customer impact > 60 min or credits likely|
|2 hours|CISO + Privacy Officer|Any hint of security/tenant-scope involvement|

### 8. Useful queries (read-only)

- Queue age by stage: `ingestion_jobs` grouped by stage, oldest `claimed_at` per stage (template in ops wiki).
- Lease health: expiry rate per stage over 5-minute windows; alert threshold in ENG-03 AI-04.
- Tenant fairness: top tenants by queued versions in the last hour vs their contracted priority lane.

### 9. After-action basics (every P1/P2)

- Timeline drafted within 24 hours from logs and chat records while memory is fresh; the Incident Commander owns factual accuracy.
- Customer-facing summary reviewed by Trust Operations before publication; service-credit decisions recorded with Finance (FIN-02 pattern).
- Runbook deltas from the incident are edited into this document within 5 business days — an unedited runbook after a P1 is a finding in itself (ENG-03).
- Game-day cadence: one staging lease-storm rehearsal per quarter (next: May 2026) so this runbook is exercised before it is needed.

_Owner: Document Operations Manager. Updated after INC-2026-0314 (2026-03-20). Next game-day: May 2026._
