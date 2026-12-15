"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import dynamic from "next/dynamic";
import { Loader2, UserRound } from "lucide-react";
import { useAuthState } from "@/lib/auth";
import {
  Consumption,
  ConsumptionRange,
  fetchMyConsumption,
  nowIso,
  startOfCurrentMonth,
} from "@/lib/consumption";
import { RangeFilter } from "@/components/stats/range-filter";

// Below-the-fold stats: keep their JS out of the initial profile bundle.
const ConsumptionPanel = dynamic(() =>
  import("@/components/stats/consumption-panel").then((m) => m.ConsumptionPanel)
);
const AiCreditsCard = dynamic(() =>
  import("@/components/stats/ai-credits-card").then((m) => m.AiCreditsCard)
);

export default function ProfilePage() {
  const { user, ready } = useAuthState();
  const router = useRouter();

  // Range starts null: Date.now() during SSR prerender is forbidden by
  // Cache Components, so the preset is resolved on first client render.
  const [range, setRange] = useState<ConsumptionRange | null>(null);
  const [presetLabel, setPresetLabel] = useState("This month");
  const [data, setData] = useState<Consumption | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (ready && !user) router.replace("/login");
  }, [ready, user, router]);

  useEffect(() => {
    if (range === null) {
      const t = setTimeout(
        () => setRange({ from: startOfCurrentMonth(), to: nowIso() }),
        0
      );
      return () => clearTimeout(t);
    }
  }, [range]);

  const userId = user?.userId;
  // Ordering guard: a slow response for an older range must not overwrite
  // a newer one's data (which would render old numbers under the new label).
  const loadSeqRef = useRef(0);
  const load = useCallback(() => {
    if (!userId || !range) return Promise.resolve();
    const seq = ++loadSeqRef.current;
    // The spinner for a range change is switched on by the RangeFilter's
    // onChange handler (sync setState is not allowed inside effects).
    return fetchMyConsumption(range)
      .then((res) => {
        if (seq !== loadSeqRef.current) return;
        setData(res);
        setError(null);
      })
      .catch((err) => {
        if (seq !== loadSeqRef.current) return;
        setError(err instanceof Error ? err.message : "Failed to load your stats");
      })
      .finally(() => {
        if (seq === loadSeqRef.current) setLoading(false);
      });
  }, [userId, range]);

  useEffect(() => {
    void load();
  }, [load]);

  const retry = useCallback(() => {
    setError(null);
    setLoading(true);
    void load();
  }, [load]);

  if (!ready || !user) {
    return (
      <main className="flex flex-1 items-center justify-center">
        <Loader2 className="size-6 animate-spin text-zinc-400" />
      </main>
    );
  }

  const initials = user.name
    .split(" ")
    .filter(Boolean)
    .map((p) => p[0])
    .slice(0, 2)
    .join("")
    .toUpperCase() || "?";

  return (
    <main className="mx-auto w-full max-w-4xl flex-1 px-4 py-10">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex items-center gap-4">
          <span className="flex size-12 shrink-0 items-center justify-center rounded-full bg-zinc-950 text-sm font-semibold text-zinc-50 dark:bg-zinc-100 dark:text-zinc-950">
            {initials}
          </span>
          <div className="min-w-0">
            <h1 className="flex items-center gap-2.5 text-2xl font-semibold tracking-tight">
              <UserRound className="size-6 text-zinc-400" />
              Profile
            </h1>
            <p className="mt-1 flex min-w-0 items-center gap-1.5 text-sm text-zinc-500">
              <span className="truncate">{user.name}</span>
              <span aria-hidden className="shrink-0 text-zinc-300 dark:text-zinc-600">·</span>
              <span className="truncate">{user.email}</span>
              <span aria-hidden className="shrink-0 text-zinc-300 dark:text-zinc-600">·</span>
              <span className="shrink-0 capitalize">{user.role.replace(/_/g, " ")}</span>
            </p>
          </div>
        </div>
        {range && (
          <RangeFilter
            value={range}
            align="right"
            onChange={(r, label) => {
              setRange(r);
              setPresetLabel(label);
              // Switch the spinner on until the new range's totals land
              // (the heading already shows the new label immediately).
              setLoading(true);
            }}
          />
        )}
      </div>

      <p className="mt-8 mb-4 text-sm font-medium text-zinc-700 dark:text-zinc-300">
        Your AI consumption · <span className="text-zinc-500">{presetLabel}</span>
      </p>
      <ConsumptionPanel data={data} loading={loading} error={error} onRetry={retry} />

      <AiCreditsCard />
    </main>
  );
}
