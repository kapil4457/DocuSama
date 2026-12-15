"use client";

import { useEffect, useRef, useState } from "react";
import { Check, Monitor, Moon, Sun } from "lucide-react";
import { Button } from "@/components/ui/button";

/**
 * Light / dark / system theme picker.
 *
 * The inline script in `app/layout.tsx` applies the stored preference
 * (`docusama.theme`) before first paint and re-applies on OS changes; this
 * component is the only writer. Selecting an option stores it and toggles
 * the `.dark` class immediately — no reload. "System" returns control to
 * the OS preference (the layout script keeps it in sync from here on).
 */

export type ThemePreference = "light" | "dark" | "system";

const THEME_STORAGE_KEY = "docusama.theme";

const OPTIONS: {
  value: ThemePreference;
  label: string;
  icon: typeof Sun;
}[] = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
];

/** Applies a preference to the document root. Mirrors the layout's
 *  init script: "light"/"dark" are absolute; anything else follows the OS. */
export function applyThemePreference(pref: ThemePreference) {
  const dark =
    pref === "dark" ||
    (pref === "system" &&
      window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
}

export function ThemeToggle() {
  // "system" until the stored preference has been read post-hydration;
  // the brief icon correction afterwards is a normal re-render, not a
  // hydration mismatch.
  const [pref, setPref] = useState<ThemePreference>("system");
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // Deferred a tick: setState synchronously in an effect body trips
    // react-hooks/set-state-in-effect (and the brief default icon first
    // paints identically to the SSR markup, so hydration stays clean).
    const t = setTimeout(() => {
      try {
        const stored = localStorage.getItem(THEME_STORAGE_KEY);
        if (stored === "light" || stored === "dark") setPref(stored);
      } catch {
        // storage unavailable; stay on "system"
      }
    }, 0);
    return () => clearTimeout(t);
  }, []);

  // Outside click + Escape close (same pattern as the account menu).
  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const select = (value: ThemePreference) => {
    setPref(value);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, value);
    } catch {
      // storage unavailable; the choice still applies for this session
    }
    applyThemePreference(value);
    setOpen(false);
  };

  const ActiveIcon = OPTIONS.find((o) => o.value === pref)?.icon ?? Monitor;

  return (
    <div ref={rootRef} className="relative">
      <Button
        variant="ghost"
        size="sm"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Theme: ${pref}. Change theme`}
        className="cursor-pointer"
      >
        <ActiveIcon className="size-4" />
      </Button>
      {open && (
        <>
          <div className="fixed inset-0 z-40" onClick={() => setOpen(false)} />
          <div
            role="menu"
            aria-label="Theme"
            className="absolute right-0 z-50 mt-2 w-40 rounded-xl border border-zinc-200/80 bg-white p-1.5 shadow-xl dark:border-zinc-700 dark:bg-zinc-800 origin-top-right animate-in drop-in duration-200 ease-out-soft"
          >
            {OPTIONS.map((o) => {
              const active = o.value === pref;
              return (
                <button
                  key={o.value}
                  type="button"
                  role="menuitemradio"
                  aria-checked={active}
                  onClick={() => select(o.value)}
                  className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-3 py-2 text-sm text-zinc-700 motion-safe:transition-colors hover:bg-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-950/30 dark:text-zinc-300 dark:hover:bg-zinc-800/70 dark:focus-visible:ring-zinc-300/30"
                >
                  <o.icon className="size-4 text-zinc-400" aria-hidden />
                  {o.label}
                  {active && (
                    <Check className="ml-auto size-3.5 text-zinc-500 dark:text-zinc-400" aria-hidden />
                  )}
                </button>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
