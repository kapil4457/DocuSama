"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { Coins, Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { fetchMyAiCredits, fetchMySpendTimeseries, AiCreditMe, UserSpendPoint } from "@/lib/ai-credits";

const UserSpendChart = dynamic(() =>
  import("@/components/stats/spend-charts").then((m) => m.UserSpendChart)
);

/** Self-service AI credit balance: this month's budget, usage, and the most
 * recent model calls. Unlimited until an org admin sets an allocation. */
export function AiCreditsCard() {
  const [data, setData] = useState<AiCreditMe | null>(null);
  const [spend, setSpend] = useState<UserSpendPoint[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [me, ts] = await Promise.all([
          fetchMyAiCredits(),
          fetchMySpendTimeseries(6),
        ]);
        if (alive) { setData(me); setSpend(ts.months ?? []); setError(null); }
      } catch (e) {
        if (alive) setError(e instanceof Error ? e.message : "Failed to load AI credits");
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => { alive = false; };
  }, [reloadKey]);

  if (loading) {
    return (
      <div className="flex justify-center py-10">
        <Loader2 className="size-5 animate-spin text-zinc-400" />
      </div>
    );
  }
  if (error || !data) {
    return (
      <div className="mt-8 flex flex-wrap items-center gap-3">
        <p className="text-sm text-zinc-500">
          AI credits unavailable {error ? `(${error})` : ""}
        </p>
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            setLoading(true);
            setReloadKey((k) => k + 1);
          }}
          className="cursor-pointer"
        >
          Try again
        </Button>
      </div>
    );
  }

  const { balance, history } = data;
  const unlimited = balance.monthlyCredits === null;
  const pct = unlimited
    ? null
    : balance.monthlyCredits! > 0
      ? Math.min(100, Math.round((balance.usedCredits / balance.monthlyCredits!) * 100))
      : 100;

  return (
    <section className="mt-8 overflow-hidden rounded-2xl border border-zinc-200/70 bg-white shadow-sm dark:border-zinc-800/70 dark:bg-zinc-800">
      <div className="flex items-center gap-3 border-b border-zinc-100 px-6 py-5 dark:border-zinc-800">
        <Coins className="size-5 text-zinc-400" aria-hidden />
        <div>
          <h2 className="text-base font-semibold tracking-tight">AI credits</h2>
          <p className="text-xs text-zinc-500">
            billed in US dollars per model call · resets on the 1st of every month
          </p>
        </div>
        <Badge className="ml-auto">
          {unlimited
            ? "Unlimited"
            : pct === 100
              ? "Exhausted"
              : `${pct}% of $${balance.monthlyCredits!.toFixed(2)}`}
        </Badge>
      </div>
      <div className="px-6 py-5">
        <div className="mb-4 grid grid-cols-1 gap-4 text-sm min-[420px]:grid-cols-2">
          <div className="rounded-lg border border-zinc-100 bg-zinc-50 px-3 py-2.5 dark:border-zinc-800/50 dark:bg-zinc-800/50">
            <div className="text-xs uppercase tracking-wide text-zinc-500">Ingestion spend</div>
            <div className="mt-1 font-semibold tabular-nums">${balance.ingestionUsd.toFixed(2)}</div>
            <div className="text-[11px] text-zinc-500">embedding documents</div>
          </div>
          <div className="rounded-lg border border-zinc-100 bg-zinc-50 px-3 py-2.5 dark:border-zinc-800/50 dark:bg-zinc-800/50">
            <div className="text-xs uppercase tracking-wide text-zinc-500">Response spend</div>
            <div className="mt-1 font-semibold tabular-nums">${balance.responseUsd.toFixed(2)}</div>
            <div className="text-[11px] text-zinc-500">chat & answer generation</div>
          </div>
        </div>
        <div className="grid grid-cols-1 gap-4 text-sm min-[480px]:grid-cols-3">
          <div>
            <div className="text-xs uppercase tracking-wide text-zinc-500">Budget</div>
            <div className="mt-1 font-semibold tabular-nums">
              {unlimited ? "Unlimited" : `$${balance.monthlyCredits!.toFixed(2)}`}
            </div>
          </div>
          <div>
            <div className="text-xs uppercase tracking-wide text-zinc-500">Spent ({balance.period})</div>
            <div className={cn("mt-1 font-semibold tabular-nums",
                balance.remainingCredits !== null && balance.remainingCredits < 0 && "text-red-600 dark:text-red-400")}>
              ${balance.usedCredits.toFixed(2)}
              {balance.remainingCredits !== null && balance.remainingCredits < 0
                ? ` (over by $${Math.abs(balance.remainingCredits).toFixed(2)})`
                : ""}
            </div>
          </div>
          <div>
            <div className="text-xs uppercase tracking-wide text-zinc-500">Remaining</div>
            <div className="mt-1 font-semibold tabular-nums">
              {balance.remainingCredits === null
                ? "Unlimited"
                : balance.remainingCredits < 0
                  ? "$0.00"
                  : `$${balance.remainingCredits.toFixed(2)}`}
            </div>
          </div>
        </div>
        {spend.length > 0 && (
          <div className="mt-5">
            <div className="mb-2 text-xs uppercase tracking-wide text-zinc-500">Monthly spend</div>
            <UserSpendChart months={spend} />
          </div>
        )}
        {!unlimited && pct !== null && (
          <div className="mt-4 h-2 overflow-hidden rounded-full bg-zinc-100 dark:bg-zinc-800/70">
            <div
              className={`h-full rounded-full ${pct >= 100 ? "bg-red-500" : "bg-emerald-500"}`}
              style={{ width: `${pct}%` }}
              role="progressbar"
              aria-label={`AI credits used: ${pct}%`}
              aria-valuenow={pct}
              aria-valuemin={0}
              aria-valuemax={100}
            />
          </div>
        )}
        {history.length > 0 && (
          <div className="mt-5">
            <div className="mb-2 text-xs uppercase tracking-wide text-zinc-500">Recent model calls</div>
            <ul className="space-y-1 text-xs text-zinc-600 dark:text-zinc-400">
              {history.slice(0, 5).map((h, i) => (
                <li key={`${h.at}-${h.model}-${h.promptTokens}-${i}`} className="flex justify-between gap-4">
                  <span className="min-w-0 flex-1 truncate">
                    {h.category === "ingestion" ? "Ingestion" : "Response"} · {h.model}
                    {h.failed ? " (failed)" : ""}
                  </span>
                  <span className="shrink-0 tabular-nums">${h.costUsd.toFixed(2)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}
