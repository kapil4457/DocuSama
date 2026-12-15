"use client";

import { useCallback, useEffect, useState } from "react";
import { Loader2, ShieldAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { apiFetch } from "@/lib/api";

export interface ReviewAction {
  id: string;
  action_type: string;
  reason: string | null;
  page_no: number | null;
  status: "pending" | "resolved" | "dismissed";
  created_at: string | null;
}

/** Ingestion findings needing human action (shared by the global-documents
 * and workspace document lists). Resolving requires org-admin rights — the
 * API enforces it; non-admins simply won't see the buttons take effect
 * (403 surfaces inline). */
export function ReviewActionsPanel({ documentId }: { documentId: string }) {
  const [actions, setActions] = useState<ReviewAction[] | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    () =>
      apiFetch<{ actions: ReviewAction[] }>(
        `/document/${encodeURIComponent(documentId)}/review-actions`
      )
        .then((res) => {
          setActions(res.actions);
          setError(null);
        })
        .catch((err) => {
          setError(err instanceof Error ? err.message : "Failed to load review actions");
          setActions([]);
        }),
    [documentId]
  );

  useEffect(() => {
    load();
  }, [load]);

  const update = useCallback(async (actionId: string, status: "resolved" | "dismissed") => {
    setBusyId(`${actionId}:${status}`);
    setError(null);
    try {
      await apiFetch(`/document/${encodeURIComponent(documentId)}/review-actions/${encodeURIComponent(actionId)}`, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update review action");
    } finally {
      setBusyId(null);
    }
  }, [documentId, load]);

  return (
    <div className="rounded-xl border border-zinc-200/70 bg-zinc-50/60 p-3 dark:border-zinc-800/30 dark:bg-zinc-800/50">
      <p className="mb-2 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-zinc-400">
        <ShieldAlert className="size-3.5" />
        Ingestion review actions
      </p>
      {error && (
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-md bg-red-50 px-2 py-1 dark:bg-red-950/40">
          <p role="alert" className="text-[11px] text-red-700 dark:text-red-300">
            {error}
          </p>
          <Button variant="outline" size="sm" onClick={() => void load()} className="h-6 cursor-pointer px-2 text-[11px]">
            Retry
          </Button>
        </div>
      )}
      {actions === null ? (
        <div className="flex items-center gap-2 py-1 text-sm text-zinc-400">
          <Loader2 className="size-3.5 animate-spin" /> Loading…
        </div>
      ) : actions.length === 0 && !error ? (
        <p className="text-xs text-zinc-500">No review actions for this document.</p>
      ) : actions.length === 0 ? null : (
        <ul className="space-y-2">
          {actions.map((a) => (
            <li
              key={a.id}
              className="flex items-start justify-between gap-3 rounded-lg border border-zinc-200/70 bg-white px-3 py-2 dark:border-zinc-700/60 dark:bg-zinc-800/60"
            >
              <div className="min-w-0">
                <p className="flex flex-wrap items-center gap-1.5 text-xs font-medium">
                  <span className="font-mono text-zinc-600 dark:text-zinc-400">{a.action_type}</span>
                  {a.page_no !== null && <span className="text-zinc-400">page {a.page_no}</span>}
                  <Badge
                    className={
                      a.status === "pending"
                        ? "rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-700 dark:bg-amber-900/50 dark:text-amber-300"
                        : "rounded-full bg-zinc-200/70 px-2 py-0.5 text-[10px] font-semibold text-zinc-600 dark:text-zinc-400"
                    }
                  >
                    {a.status}
                  </Badge>
                </p>
                {a.reason && (
                  <p className="mt-0.5 break-words text-[11px] text-zinc-500">
                    {a.reason}
                  </p>
                )}
              </div>
              {a.status === "pending" && (
                <div className="flex shrink-0 gap-1.5">
                  <Button
                    variant="outline"
                    size="sm"
                    className="cursor-pointer disabled:cursor-not-allowed"
                    disabled={busyId !== null}
                    aria-label={`Dismiss ${a.action_type} review action`}
                    onClick={() => update(a.id, "dismissed")}
                  >
                    {busyId === `${a.id}:dismissed` && <Loader2 className="size-3.5 animate-spin" />}
                    Dismiss
                  </Button>
                  <Button
                    size="sm"
                    className="cursor-pointer disabled:cursor-not-allowed"
                    disabled={busyId !== null}
                    aria-label={`Resolve ${a.action_type} review action`}
                    onClick={() => update(a.id, "resolved")}
                  >
                    {busyId === `${a.id}:resolved` && <Loader2 className="size-3.5 animate-spin" />}
                    Resolve
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
