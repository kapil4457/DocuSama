"use client";

import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Coins, Loader2, ChevronLeft, Save, Users } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { useAuthState } from "@/lib/auth";
import { apiFetch } from "@/lib/api";
import { useToastHelpers } from "@/components/ui/toast";
import { RateLimitError } from "@/lib/rate-limit";
import {
  AiCreditOrgSummary,
  AllocationHistoryEntry,
  fetchAllocationHistory,
  fetchOrgCreditSummary,
  fetchOrgSpendTimeseries,
  setAiCreditAllocation,
  MonthlySpendPoint,
} from "@/lib/ai-credits";
import dynamic from "next/dynamic";

const OrgSpendChart = dynamic(() =>
  import("@/components/stats/spend-charts").then((m) => m.OrgSpendChart)
);

interface MemberRow {
  id: string;
  name: string;
  email: string;
  role: string;
}

/** Org super-admin view: grant monthly AI credits per member and see the
 * per-member usage that forms the org's monthly charging basis. */
export default function AiCreditsPage() {
  const { user, ready } = useAuthState();
  const router = useRouter();
  const { success, error: toastError } = useToastHelpers();

  const [summary, setSummary] = useState<AiCreditOrgSummary | null>(null);
  const [members, setMembers] = useState<MemberRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [period, setPeriod] = useState("");
  // Uncommitted period text: typing must not fetch. Committed after a
  // 300ms pause (or on blur) once it looks like a YYYY-MM period.
  const [periodDraft, setPeriodDraft] = useState<string | null>(null);
  const lastLoadKeyRef = useRef<string | null>(null);
  // pending edits keyed by userId
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [savingId, setSavingId] = useState<string | null>(null);
  // server-driven: persisted allocations by userId (absence = unlimited)
  const [allocations, setAllocations] = useState<Record<string, number>>({});
  const [timeseries, setTimeseries] = useState<MonthlySpendPoint[]>([]);
  // Guards load() ordering: a slow response for an older period must not
  // overwrite a newer one (which would also revert the period input).
  const loadSeqRef = useRef(0);
  // per-member allocation audit trail: userId → entries (fetched on expand)
  const [historyByUser, setHistoryByUser] = useState<Record<string, AllocationHistoryEntry[]>>({});
  const [historyOpen, setHistoryOpen] = useState<Record<string, boolean>>({});
  const [historyLoading, setHistoryLoading] = useState<string | null>(null);
  const usageByUser = useMemo(
    () => new Map((summary?.usage ?? []).map((u) => [u.userId, u])),
    [summary]
  );

  const isAdmin = user?.role === "org_super_admin" || user?.role === "super_admin";
  const orgId = user?.organizationId ?? null;

  useEffect(() => {
    if (ready && !user) {
      router.replace(`/login?next=${encodeURIComponent(window.location.pathname)}`);
    }
  }, [ready, user, router]);

  const load = useCallback(
    (force = false) => {
      if (!orgId) return Promise.resolve();
      const key = `${orgId}|${period}`;
      if (!force && lastLoadKeyRef.current === key) return Promise.resolve();
      lastLoadKeyRef.current = key;
      const seq = ++loadSeqRef.current;
      return Promise.all([
        fetchOrgCreditSummary(orgId, period),
        apiFetch<{ users: MemberRow[] }>(
          `/user/organization/${encodeURIComponent(orgId)}/users?page=1&pageSize=100`
        ),
        fetchOrgSpendTimeseries(orgId, 6),
      ])
        .then(([data, memberRes, ts]) => {
          if (seq !== loadSeqRef.current) return; // superseded by a newer load
          setSummary(data);
          setMembers(memberRes.users ?? []);
          setTimeseries(ts.months ?? []);
          setPeriod(data.period);
          setPeriodDraft(data.period);
          setAllocations(
            Object.fromEntries(
              (data.allocations ?? []).map((a) => [a.userId, a.monthlyCents / 100])
            )
          );
          setError(null);
        })
        .catch((e) => {
          if (seq !== loadSeqRef.current) return;
          setError(e instanceof Error ? e.message : "Failed to load AI credits");
        })
        .finally(() => {
          if (seq === loadSeqRef.current) setLoading(false);
        });
    },
    [orgId, period]
  );

  useEffect(() => {
    if (!isAdmin || !orgId) return;
    void load();
  }, [isAdmin, orgId, load]);

  // Debounce period typing into a commit (valid YYYY-MM or empty = current).
  useEffect(() => {
    if (periodDraft === null || periodDraft === period) return;
    if (periodDraft !== "" && !/^\d{4}-\d{2}$/.test(periodDraft)) return;
    const t = setTimeout(() => setPeriod(periodDraft), 300);
    return () => clearTimeout(t);
  }, [periodDraft, period]);

  const toggleHistory = async (userId: string) => {
    const next = !historyOpen[userId];
    setHistoryOpen((prev) => ({ ...prev, [userId]: next }));
    if (!next || historyByUser[userId]) return;
    setHistoryLoading(userId);
    try {
      const res = await fetchAllocationHistory(orgId!, userId);
      setHistoryByUser((prev) => ({ ...prev, [userId]: res.entries ?? [] }));
    } catch (e) {
      toastError("Failed to load history", e instanceof Error ? e.message : "Unknown error");
    } finally {
      setHistoryLoading(null);
    }
  };

  const save = async (userId: string) => {
    const raw = drafts[userId];
    if (raw === undefined) return;
    const value = Number(raw);
    if (!Number.isFinite(value) || value < 0) {
      toastError("Invalid allocation", "Budget must be a non-negative dollar amount.");
      return;
    }
    setSavingId(userId);
    try {
      const res = await setAiCreditAllocation(orgId!, userId, value);
      setDrafts((prev) => {
        const next = { ...prev };
        delete next[userId];
        return next;
      });
      // The PUT response carries the persisted value: update the badge
      // locally instead of refetching all three endpoints.
      setAllocations((prev) => ({ ...prev, [userId]: res.monthlyDollars }));
      success("Allocation saved", `$${value.toFixed(2)}/month granted`);
    } catch (e) {
      if (e instanceof RateLimitError) {
        toastError("Rate limited", `Try again in ${e.retryAfterSeconds}s`);
      } else {
        toastError("Failed to save", e instanceof Error ? e.message : "Unknown error");
      }
    } finally {
      setSavingId(null);
    }
  };

  if (!ready || !user) {
    return (
      <main className="flex flex-1 items-center justify-center px-4">
        <Loader2 className="size-6 animate-spin text-zinc-400" />
      </main>
    );
  }

  if (!isAdmin) {
    return (
      <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-10">
        <div className="rounded-lg border border-zinc-200 bg-white p-6 dark:border-zinc-800 dark:bg-zinc-800">
          <h1 className="text-lg font-semibold">AI credits</h1>
          <p className="mt-2 text-sm text-zinc-500">
            Only organization super admins can manage member AI credit
            allocations. Your own balance is on your profile page.
          </p>
          <Button variant="outline" className="mt-4" onClick={() => router.push("/profile")}>
            <ChevronLeft className="size-4" /> Back
          </Button>
        </div>
      </main>
    );
  }

  if (!orgId) {
    // Platform super admins have no organization of their own, so there
    // are no member allocations to manage here.
    return (
      <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-10">
        <div className="rounded-lg border border-zinc-200 bg-white p-6 dark:border-zinc-800 dark:bg-zinc-800">
          <h1 className="text-lg font-semibold">AI credits</h1>
          <p className="mt-2 text-sm text-zinc-500">
            AI credit allocations are managed per organization. Open an
            organization from Manage Organizations to adjust its members&apos;
            budgets.
          </p>
          <Button variant="outline" className="mt-4" onClick={() => router.push("/")}>
            <ChevronLeft className="size-4" /> Back
          </Button>
        </div>
      </main>
    );
  }

  return (
    <main className="mx-auto w-full max-w-4xl flex-1 px-4 py-10">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2.5 text-2xl font-semibold tracking-tight">
            <Coins className="size-6 text-zinc-400" />
            AI credits
          </h1>
          <p className="mt-1 text-sm text-zinc-500">
            Set each member&apos;s monthly AI budget in dollars. Usage resets on
            the 1st of every month.
          </p>
        </div>
        <Button variant="outline" onClick={() => router.push("/my-organization")}>
          <ChevronLeft className="size-4" /> Organization
        </Button>
      </div>

      {loading ? (
        <div className="flex justify-center py-24">
          <Loader2 className="size-6 animate-spin text-zinc-400" />
        </div>
      ) : error ? (
        <div className="mt-8 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-700 dark:border-red-800 dark:bg-red-950 dark:text-red-300">
          <span role="alert">{error}</span>
          <Button
            variant="outline"
            size="sm"
            className="cursor-pointer"
            onClick={() => {
              setError(null);
              setLoading(true);
              void load(true);
            }}
          >
            Try again
          </Button>
        </div>
      ) : (
        <>
          <section className="mt-8">
            <div className="mb-3 grid grid-cols-1 gap-3 text-sm sm:grid-cols-3">
              <div className="rounded-lg border border-zinc-200 bg-white px-4 py-3 dark:border-zinc-800 dark:bg-zinc-800">
                <div className="text-xs uppercase tracking-wide text-zinc-500">Ingestion (period)</div>
                <div className="mt-1 text-lg font-semibold tabular-nums">
                  ${(summary?.ingestionCostUsd ?? 0).toFixed(2)}
                </div>
                <div className="text-[11px] text-zinc-500">document embedding</div>
              </div>
              <div className="rounded-lg border border-zinc-200 bg-white px-4 py-3 dark:border-zinc-800 dark:bg-zinc-800">
                <div className="text-xs uppercase tracking-wide text-zinc-500">Response (period)</div>
                <div className="mt-1 text-lg font-semibold tabular-nums">
                  ${(summary?.responseCostUsd ?? 0).toFixed(2)}
                </div>
                <div className="text-[11px] text-zinc-500">chat & generation</div>
              </div>
              <div className="rounded-lg border border-zinc-200 bg-white px-4 py-3 dark:border-zinc-800 dark:bg-zinc-800">
                <div className="text-xs uppercase tracking-wide text-zinc-500">Total (period)</div>
                <div className="mt-1 text-lg font-semibold tabular-nums">
                  ${(summary?.totalCostUsd ?? 0).toFixed(2)}
                </div>
                <div className="text-[11px] text-zinc-500">both categories</div>
              </div>
            </div>
            <h2 className="mb-3 text-lg font-semibold tracking-tight">Monthly spend</h2>
            <OrgSpendChart months={timeseries} />
          </section>

          <section className="mt-8">
            <div className="mb-3 flex flex-wrap items-center gap-3">
              <h2 className="text-lg font-semibold tracking-tight">
                Usage — {summary?.period ?? period}
              </h2>
              <Badge>
                {summary?.activeUsers ?? 0} active of {summary?.seats ?? 0} members
              </Badge>
              <div className="ml-auto flex items-center gap-2">
                <Input
                  value={periodDraft ?? period}
                  onChange={(e) => setPeriodDraft(e.target.value)}
                  onBlur={() => {
                    if (
                      periodDraft !== null &&
                      periodDraft !== period &&
                      periodDraft !== "" &&
                      !/^\d{4}-\d{2}$/.test(periodDraft)
                    ) {
                      setPeriodDraft(period);
                    }
                  }}
                  placeholder="YYYY-MM"
                  className="w-28"
                  aria-label="Billing period"
                />
              </div>
            </div>
            {!summary?.usage.length ? (
              <p className="text-sm text-zinc-500">
                No AI usage recorded for this period yet.
              </p>
            ) : (
              <div className="overflow-hidden rounded-lg border border-zinc-200 dark:border-zinc-800">
                <div className="overflow-x-auto"><table className="w-full min-w-[560px] text-sm">
                  <thead className="bg-zinc-50 text-left text-xs uppercase tracking-wide text-zinc-500 dark:bg-zinc-800/50">
                    <tr>
                      <th scope="col" className="px-4 py-2.5">Member</th>
                      <th scope="col" className="px-4 py-2.5 text-right">Calls</th>
                      <th scope="col" className="px-4 py-2.5 text-right">Ingestion</th>
                      <th scope="col" className="px-4 py-2.5 text-right">Response</th>
                      <th scope="col" className="px-4 py-2.5 text-right">Total</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summary.usage.map((u) => (
                      <tr key={u.userId} className="border-t border-zinc-100 dark:border-zinc-800">
                        <td className="px-4 py-2.5">
                          <div className="font-medium">{u.userName}</div>
                          <div className="text-xs text-zinc-500">{u.userEmail}</div>
                        </td>
                        <td className="px-4 py-2.5 text-right tabular-nums">{u.calls}</td>
                        <td className="px-4 py-2.5 text-right tabular-nums">${u.ingestionUsd.toFixed(2)}</td>
                        <td className="px-4 py-2.5 text-right tabular-nums">${u.responseUsd.toFixed(2)}</td>
                        <td className="px-4 py-2.5 text-right font-medium tabular-nums">${u.costUsd.toFixed(2)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table></div>
              </div>
            )}
          </section>

          <section className="mt-10">
            <div className="mb-4 flex items-center gap-2">
              <Users className="size-4.5 text-zinc-400" />
              <h2 className="text-lg font-semibold tracking-tight">Member allocations</h2>
            </div>
            <p className="mb-4 text-sm text-zinc-500">
              Members without an allocation have unlimited AI usage. Setting a
              value starts enforcing the monthly budget immediately.
            </p>
            <div className="space-y-3">
              {members.map((m) => {
                const allocation = allocations[m.id];
                const draft = drafts[m.id];
                const usage = usageByUser.get(m.id);
                return (
                  <Fragment key={m.id}>
                  <div
                    className="flex flex-wrap items-center gap-3 rounded-lg border border-zinc-200 bg-white px-4 py-3 dark:border-zinc-800 dark:bg-zinc-800"
                  >
                    <div className="min-w-40 flex-1">
                      <div className="text-sm font-medium">{m.name}</div>
                      <div className="text-xs text-zinc-500">{m.email}</div>
                    </div>
                    <span className="text-xs tabular-nums text-zinc-500">
                      {usage
                        ? `$${usage.ingestionUsd.toFixed(2)} ing + $${usage.responseUsd.toFixed(2)} resp`
                        : "no usage"}
                    </span>
                    <Badge>
                      {allocation === undefined
                        ? "unlimited"
                        : `$${allocation.toFixed(2)}/month`}
                    </Badge>
                    <Input
                      value={draft ?? ""}
                      onChange={(e) =>
                        setDrafts((prev) => ({ ...prev, [m.id]: e.target.value }))
                      }
                      placeholder="dollars/month"
                      inputMode="decimal"
                      className="w-36"
                      aria-label={`Monthly dollars for ${m.name}`}
                    />
                    <Button
                      size="sm"
                      disabled={draft === undefined || savingId === m.id}
                      onClick={() => save(m.id)}
                    >
                      {savingId === m.id ? (
                        <Loader2 className="size-4 animate-spin" />
                      ) : (
                        <Save className="size-4" />
                      )}
                      Save
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-expanded={!!historyOpen[m.id]}
                      onClick={() => toggleHistory(m.id)}
                    >
                      History
                    </Button>
                  </div>
                  {historyOpen[m.id] && (
                  <div className="rounded-lg border border-zinc-200 bg-zinc-50 px-4 py-3 dark:border-zinc-800/60 dark:bg-zinc-800/50">
                  <div className="mb-2 text-xs font-medium uppercase tracking-wide text-zinc-500">
                    Allocation history — {m.name}
                  </div>
                  {historyLoading === m.id ? (
                    <Loader2 className="size-4 animate-spin text-zinc-400" />
                  ) : (historyByUser[m.id] ?? []).length === 0 ? (
                    <p className="text-xs text-zinc-500">
                      No allocation changes recorded yet.
                    </p>
                  ) : (
                    <ul className="space-y-1 text-xs text-zinc-600 dark:text-zinc-400">
                      {(historyByUser[m.id] ?? []).map((h, i) => (
                        <li key={i} className="flex flex-wrap justify-between gap-2">
                          <span>
                            <span className="font-medium tabular-nums">
                              ${(h.monthlyCents / 100).toFixed(2)}/month
                            </span>
                            {h.previousCents !== null && (
                              <span className="text-zinc-500">
                                {" "}(was ${(h.previousCents / 100).toFixed(2)})
                              </span>
                            )}
                            {h.note ? <span className="text-zinc-500"> · {h.note}</span> : null}
                          </span>
                          <span className="text-zinc-500">
                            by {h.changedByName} · {new Date(h.at).toLocaleString()}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
                  )}
                  </Fragment>
                );
              })}
            </div>
          </section>
        </>
      )}
    </main>
  );
}
