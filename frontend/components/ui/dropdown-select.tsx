"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Check, ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";

export interface DropdownOption {
  value: string;
  label: string;
  hint?: string;
}

/**
 * Styled dropdown (custom listbox) — the native <select> popup can't be
 * styled, so anything user-facing uses this: a button trigger + a
 * floating panel matching the app's cards, with a check on the active
 * option, outside-click close, and Escape support.
 */
export function DropdownSelect({
  value,
  options,
  onChange,
  placeholder = "Select…",
  ariaLabel,
  className,
  align = "left",
  disabled = false,
}: {
  value: string;
  options: DropdownOption[];
  onChange: (value: string) => void;
  placeholder?: string;
  ariaLabel?: string;
  className?: string;
  align?: "left" | "right";
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const listboxId = useId();

  const onPanelKeyDown = (e: React.KeyboardEvent) => {
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) return;
    const buttons = Array.from(
      e.currentTarget.querySelectorAll<HTMLButtonElement>("button[role='option']")
    );
    if (buttons.length === 0) return;
    const current = buttons.indexOf(document.activeElement as HTMLButtonElement);
    let next = current;
    if (e.key === "ArrowDown") next = current < 0 ? 0 : Math.min(current + 1, buttons.length - 1);
    else if (e.key === "ArrowUp") next = current < 0 ? buttons.length - 1 : Math.max(current - 1, 0);
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = buttons.length - 1;
    e.preventDefault();
    buttons[next]?.focus();
  };
  const selected = options.find((o) => o.value === value);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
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

  return (
    <div ref={ref} className={cn("relative", className)}>
      <button
        type="button"
        aria-haspopup="listbox"
        aria-controls={listboxId}
        aria-expanded={open}
        aria-label={ariaLabel}
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
        className={cn(
          "flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left text-sm shadow-sm motion-safe:transition-colors",
          "focus:border-zinc-400 focus:outline-none focus:ring-2 focus:ring-zinc-950/25 dark:focus:ring-zinc-300/25",
          disabled && "cursor-not-allowed opacity-60",
          open
            ? "border-zinc-400 ring-2 ring-zinc-950/25 dark:border-zinc-500 dark:ring-zinc-300/25"
            : "border-zinc-300 hover:border-zinc-400 dark:border-zinc-600",
          "bg-white dark:bg-zinc-800"
        )}
      >
        <span className={cn("truncate", selected ? "text-zinc-900 dark:text-zinc-100" : "text-zinc-400")}>
          {selected ? selected.label : placeholder}
        </span>
        <ChevronDown className={cn("size-4 shrink-0 text-zinc-400 motion-safe:transition-transform", open && "rotate-180")} aria-hidden />
      </button>
      {open && (
        <div
          id={listboxId}
          role="listbox"
          onKeyDown={onPanelKeyDown}
          className={cn(
            "absolute z-50 mt-1 max-h-64 w-full overflow-y-auto rounded-lg border animate-in fade-in duration-150 ease-out-soft",
            "border-zinc-200 bg-white shadow-xl dark:border-zinc-700 dark:bg-zinc-800",
            align === "right" ? "right-0" : "left-0"
          )}
        >
          {options.length === 0 && (
            <div className="px-3 py-2.5 text-sm text-zinc-500">No options</div>
          )}
          {options.map((o) => {
            const active = o.value === value;
            return (
              <button
                key={o.value}
                type="button"
                role="option"
                aria-selected={active}
                onClick={() => {
                  onChange(o.value);
                  setOpen(false);
                }}
                className={cn(
                  "flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-sm",
                  active
                    ? "bg-zinc-100 font-medium text-zinc-900 dark:bg-zinc-800 dark:text-zinc-50"
                    : "text-zinc-700 hover:bg-zinc-50 dark:text-zinc-300 dark:hover:bg-zinc-800/50"
                )}
              >
                <span className="min-w-0">
                  <span className="block truncate">{o.label}</span>
                  {o.hint && (
                    <span className="block truncate text-[11px] text-zinc-500">{o.hint}</span>
                  )}
                </span>
                {active && <Check className="size-4 shrink-0 text-zinc-700 dark:text-zinc-200" aria-hidden />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
