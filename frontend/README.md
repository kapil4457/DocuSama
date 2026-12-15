# DocuSama Frontend — Web Application Guide

The frontend is the **Next.js 16 (App Router) web client** for DocuSama: chat with
your organization's documents over SSE, manage workspaces, members, and documents,
configure personal MCP servers, and administer AI-credit budgets. This guide is
self-sufficient for frontend work; for the whole-system view start at the
[root README](../README.md), and for API contracts see the
[backend guide](../backend/README.md).

> **Next.js version warning.** This project pins **Next.js 16.4.6** (React 19.3.0),
> which has breaking changes versus older Next versions. Before writing frontend
> code, read the relevant guide in `node_modules/next/dist/docs/` (resolved from
> this directory). The machine-managed warning block in
> [`AGENTS.md`](AGENTS.md) is re-added by `next dev` — keep it committed; do not
> treat its removal as a cleanup.

| Fact | Value |
|---|---|
| Framework | Next.js 16.4.6, App Router (`app/`), React 19.3.0, TypeScript 5 |
| Styling | Tailwind CSS 4.3.3 via `@tailwindcss/turbopack`; `clsx` + `tailwind-merge`, `class-variance-authority` |
| Scripts | `dev`, `build`, `start`, `lint` — **no test script** (build + lint is the gate) |
| Backend URL | `NEXT_PUBLIC_API_URL`, default `http://localhost:8000` (`lib/config.ts`); **there is no `.env.example`** — create `.env.local` if you need the override |
| Markdown | `react-markdown` + `remark-gfm` for chat answers |

## Contents

- [1. Quickstart](#1-quickstart)
- [2. Route map](#2-route-map)
- [3. Architecture](#3-architecture)
- [4. The API client and resilient UX contract](#4-the-api-client-and-resilient-ux-contract)
- [5. Component and library map](#5-component-and-library-map)
- [6. AI credits UI](#6-ai-credits-ui)
- [7. Configuration and security headers](#7-configuration-and-security-headers)
- [8. Verification](#8-verification)

---

## 1. Quickstart

```bash
cd frontend
npm install
npm run dev        # http://localhost:3000 (backend CORS allows this origin by default)
npm run build && npm run lint
```

The only environment variable is optional:

```bash
# .env.local (only if the API is not at the default)
NEXT_PUBLIC_API_URL=http://localhost:8000
```

`API_BASE` (`lib/config.ts`) strips trailing slashes, so both
`http://localhost:8000` and `http://localhost:8000/` work. The backend must allow
this origin via `CORS_ALLOWED_ORIGINS` (default already includes
`http://localhost:3000`).

---

## 2. Route map

15 page routes (`app/**/page.tsx`) plus root/error boundaries
(`error.tsx`, `global-error.tsx`, `loading.tsx`, `not-found.tsx`):

| Route | Purpose |
|---|---|
| `/` | Landing / entry |
| `/login` | Authentication |
| `/change-password` | Forced temporary-password change (account is confined here until changed) |
| `/chat` | Conversation list → new chat |
| `/chat/[conversationId]` | Chat surface: SSE streaming, step timeline, sources dialog, markdown answers |
| `/workspaces` | Workspace list + management |
| `/workspace/[id]` | Workspace detail: documents (upload/review), members |
| `/global-documents` | Organization-wide (global-scope) documents |
| `/settings` | Personal settings: MCP server config + tool-calling toggle, AI-credit balance card |
| `/profile` | User profile |
| `/my-organization` | Organization members + administration |
| `/my-organization/ai-credits` | Org super-admin: per-member monthly budgets, usage by category, allocation audit trail |
| `/manage-organizations` | Organization management (platform-level views) |
| `/admin/ai-gateways` | Platform super-admin only: gateway registry, model catalog/prices, per-org task chains |
| `/doc-guide` | In-app documentation guide |

Access is ultimately enforced by the backend (roles: `participant`, `org_admin`,
`org_super_admin`, `super_admin`); the UI hides surfaces the signed-in role cannot
use, but the API remains the authority — e.g. `/admin/ai-gateways` calls fail for
non-super-admins regardless of navigation.

---

## 3. Architecture

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","secondaryColor":"#e2e8f0","tertiaryColor":"#ffffff","clusterBkg":"#f8fafc","clusterBorder":"#cbd5e1","fontSize":"13px"}}}%%
flowchart TB
    subgraph app["app/ — App Router routes"]
        PAGES["pages: chat · workspaces · settings<br/>my-organization · admin · auth flows"]
        LAYOUT["layout.tsx · navbar/footer<br/>error / loading / not-found boundaries"]
    end
    subgraph comp["components/"]
        UI["ui/ — design-system primitives<br/>button, card, dialog, toast, banners"]
        CHAT["chat/ — markdown renderer,<br/>sources dialog"]
        DOCS["documents/ — upload +<br/>review-actions panel"]
        STATS["stats/ — consumption & spend charts<br/>(hand-rolled SVG)"]
    end
    subgraph lib["lib/ — clients & plumbing"]
        API["api.ts — apiFetch<br/>401 refresh · 402/429 events"]
        AUTH["auth.ts — session store<br/>(access + refresh tokens)"]
        CHATLIB["chat.ts — SSE stream parser"]
        UP["upload.ts / upload-utils.ts<br/>presigned PUT flow"]
        DOMAIN["ai-credits.ts · ai-model-config.ts<br/>consumption.ts · rate-limit.ts · config.ts"]
    end
    BACKEND[("Backend API<br/>REST + SSE")]
    PAGES --> UI
    PAGES --> CHAT
    PAGES --> DOCS
    PAGES --> STATS
    UI --> API
    CHAT --> CHATLIB
    DOCS --> UP
    STATS --> DOMAIN
    API --> AUTH
    API --> BACKEND
    CHATLIB --> BACKEND
    UP --> BACKEND
```

State is deliberately light: server data is fetched through `lib/` clients at
route level, session state lives in `lib/auth.ts` (localStorage-backed user +
tokens), and cross-component policy signals (rate-limit countdown, credits
banner) travel through typed DOM custom events — no global store dependency
exists in `package.json`.

---

## 4. The API client and resilient UX contract

`lib/api.ts` (`apiFetch`) is the single funnel for REST calls. Its contract —
backend policies are **surfaced, never hidden**:

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#f8fafc","primaryTextColor":"#0f172a","primaryBorderColor":"#94a3b8","lineColor":"#64748b","fontSize":"13px"}}}%%
sequenceDiagram
    autonumber
    participant UI as Page / component
    participant A as apiFetch (lib/api.ts)
    participant B as Backend
    participant S as Session (lib/auth.ts)
    UI->>A: apiFetch(path)
    A->>B: fetch + Bearer access token (30s timeout)
    alt 401
        B-->>A: 401
        A->>B: POST /user/refresh (single-flight, 10s)
        A->>S: store rotated tokens (if same user)
        A->>B: retry original request once
    end
    alt 402 credits exhausted
        B-->>A: 402
        A-->>UI: docusama:credits-exhausted event → persistent banner
    end
    alt 429 rate limited
        B-->>A: 429 + Retry-After
        A-->>UI: rate-limit event (lib/rate-limit.ts) → countdown banner
    end
    alt 403 temporary password
        B-->>A: 403 "temporary password…"
        A-->>UI: hard navigate to /change-password
    end
```

- **401** → silent single-flight refresh (`tryRefreshToken`), retry once; if
  refresh fails the session is cleared (logout). A re-read guard prevents a stale
  refresh from resurrecting a logged-out/switched session.
- **402** → `CREDITS_EXHAUSTED_EVENT`; the credits banner (`components/ui/credits-banner.tsx`)
  points the member at their org admin.
- **429** → `Retry-After` parsed (delta-seconds or HTTP-date) into a global
  countdown banner (`components/ui/rate-limit-banner.tsx`). Both the REST path
  and the SSE stream path detect it.
- **403 temporary-password** → full navigation to `/change-password` (except on
  the change-password/logout calls themselves).
- Errors surface the backend's structured `{error, detail}` shape; chat SSE
  parsing (`lib/chat.ts`) handles step/done/error events and mid-stream
  402/429 responses.

---

## 5. Component and library map

```text
components/
├── ui/          badge, button, card, dialog, dropdown-select, input, label,
│                toast, credits-banner, rate-limit-banner
├── chat/        markdown.tsx (react-markdown + remark-gfm), sources-dialog.tsx
├── documents/   review-actions-panel.tsx (ingestion review queue UI)
├── stats/       ai-credits-card, consumption-panel, range-filter, spend-charts (SVG)
└── navbar.tsx · footer.tsx · footer-year.tsx · theme-toggle.tsx (light/dark/system)

lib/
├── config.ts    API_BASE (NEXT_PUBLIC_API_URL, default http://localhost:8000)
├── api.ts       apiFetch: auth header, timeouts, 401 refresh, 402/429/403 handling
├── auth.ts      getUser/setUser session persistence
├── chat.ts      SSE streaming client for /chat/.../messages/stream
├── upload.ts · upload-utils.ts   register/init → presigned PUT → register/complete
├── ai-credits.ts · ai-model-config.ts · consumption.ts   domain API clients
├── rate-limit.ts  Retry-After parsing + RateLimitError + events
└── utils.ts     cn() class merging (clsx + tailwind-merge)
```

Upload UX mirrors the backend lifecycle: init returns a presigned PUT, bytes go
directly to object storage, complete flips the version to `uploaded`; document
rows then poll/show status until `available` (or `security_failed` /
`processing_failed`, with review actions surfaced in the documents panel for org
admins to resolve/dismiss).

---

## 6. AI credits UI

- **Member** — Settings: monthly budget, spent (split **ingestion** vs **response**),
  remaining, plus a stacked monthly spend chart (`components/stats/`).
- **Org super-admin** — My Organization → AI credits (`/my-organization/ai-credits`):
  set per-member monthly budgets in dollars, per-member usage by category for the
  period, org monthly spend stacked by member (the charging basis:
  seats × per-member usage), and the allocation audit trail (who changed what,
  when, from what value).

Units: budgets are integer **cents** (1 credit = 1 US cent) on the API; the UI
presents dollars.

---

## 7. Configuration and security headers

`next.config.ts` sets `poweredByHeader: false`, `reactStrictMode: true`,
`experimental.agentFeedback: true` (the managed block in `AGENTS.md`),
`optimizePackageImports: ["lucide-react"]`, `cacheComponents` +
`partialPrefetching`, Turbopack CSS handling, and global response headers on
every route: `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
`Referrer-Policy: strict-origin-when-cross-origin`,
`Permissions-Policy: camera=(), microphone=(), geolocation=()`, and a
Content-Security-Policy (`default-src 'self'`; inline scripts/styles allowed for
Next hydration; cross-origin `connect-src` allowed because the backend API and
presigned upload URLs are cross-origin by design).

---

## 8. Verification

There is **no frontend test runner** in `package.json`. The gate is:

```bash
npm run build && npm run lint
```

Backend and evaluation suites run in CI (`.github/workflows/tests.yml`); the
same workflow also runs a **frontend job** (`npm ci` → lint → build) so
type/build errors fail the pipeline, not just a local run. When behavior
changes, verify the affected flow manually against a running backend (chat
SSE, upload lifecycle, 402/429 banners, temporary-password confinement,
light/dark/system theme switching).

System context: [root README](../README.md) · API:
[backend README](../backend/README.md) · Worker:
[document_service README](../document_service/README.md)
