"use client";

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { BatteryLow, X } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * Global AI-credits-exhausted banner. Mounted once in the root layout; any
 * 402 from apiFetch or the SSE stream dispatches the event and this banner
 * pops up. Stays visible until dismissed (no countdown — the fix is an
 * allocation change, not time passing).
 */
export function CreditsExhaustedBanner() {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const onExhausted = () => setVisible(true);
    window.addEventListener("docusama:credits-exhausted", onExhausted);
    return () => window.removeEventListener("docusama:credits-exhausted", onExhausted);
  }, []);

  if (!visible || typeof document === "undefined") return null;

  return createPortal(
    <div className="fixed inset-x-0 top-0 z-[100] flex justify-center px-4 pt-3 pointer-events-none">
      <div
        role="alert"
        className={cn(
          "pointer-events-auto flex items-center gap-3 rounded-lg border border-red-300 bg-red-50 px-4 py-2.5 shadow-md animate-in drop-in duration-200 ease-out-soft",
          "dark:border-red-700/60 dark:bg-red-950 dark:text-red-100"
        )}
      >
        <BatteryLow className="h-4 w-4 shrink-0 text-red-600 dark:text-red-400" aria-hidden />
        <p className="text-sm">
          <span className="font-medium">Monthly AI budget exhausted.</span>{" "}
          Ask your organization admin for a higher budget, or wait for the
          next month&apos;s reset.
        </p>
        <button
          type="button"
          aria-label="Dismiss"
          onClick={() => setVisible(false)}
          className="ml-1 cursor-pointer rounded p-1 text-red-600 hover:bg-red-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-600/50 dark:text-red-400 dark:hover:bg-red-900/50"
        >
          <X className="h-4 w-4" aria-hidden />
        </button>
      </div>
    </div>,
    document.body
  );
}
