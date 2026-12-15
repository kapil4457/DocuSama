"use client";

import * as React from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";

interface DialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  children: React.ReactNode;
}

const DialogLabelContext = React.createContext<{ titleId: string; descriptionId: string } | null>(null);

// Reference-counted body scroll lock so nested dialogs don't clobber
// each other's overflow handling.
let scrollLockCount = 0;
function lockScroll() {
  scrollLockCount += 1;
  if (scrollLockCount === 1) document.body.style.overflow = "hidden";
}
function unlockScroll() {
  scrollLockCount = Math.max(0, scrollLockCount - 1);
  if (scrollLockCount === 0) document.body.style.overflow = "";
}

function Dialog({ open, onOpenChange, children, contentClassName }: DialogProps & { contentClassName?: string }) {
  const panelRef = React.useRef<HTMLDivElement>(null);
  const restoreFocusRef = React.useRef<HTMLElement | null>(null);
  const wasOpenRef = React.useRef(false);
  const titleId = React.useId();
  const descriptionId = React.useId();

  React.useEffect(() => {
    if (!open) {
      if (wasOpenRef.current) {
        wasOpenRef.current = false;
        unlockScroll();
        const target = restoreFocusRef.current;
        restoreFocusRef.current = null;
        if (target && document.contains(target)) target.focus();
      }
      return;
    }
    if (wasOpenRef.current) return; // onOpenChange identity churn: do not re-lock/refocus
    wasOpenRef.current = true;
    restoreFocusRef.current = document.activeElement as HTMLElement | null;
    lockScroll();

    const panel = panelRef.current;
    if (panel) {
      const preferred =
        panel.querySelector<HTMLElement>("[data-autofocus]") ?? panel;
      preferred.focus({ preventScroll: true });
    }
  }, [open]);

  React.useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onOpenChange(false);
        return;
      }
      if (e.key !== "Tab" || !panelRef.current) return;
      const focusables = Array.from(
        panelRef.current.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        )
      ).filter((el) => !el.hasAttribute("disabled") && el.offsetParent !== null);
      if (focusables.length === 0) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
    };
  }, [open, onOpenChange]);

  // Final cleanup if unmounted while open.
  React.useEffect(
    () => () => {
      if (wasOpenRef.current) {
        wasOpenRef.current = false;
        unlockScroll();
      }
    },
    []
  );

  if (!open || typeof document === "undefined") return null;

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 overflow-y-auto">
      <div
        className="absolute inset-0 bg-zinc-950/40 backdrop-blur-sm animate-in fade-in duration-200"
        onClick={() => onOpenChange(false)}
      />
      <DialogLabelContext.Provider value={{ titleId, descriptionId }}>
        <div
          ref={panelRef}
          tabIndex={-1}
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          aria-describedby={descriptionId}
          className={cn(
            "relative z-10 w-full max-w-md rounded-2xl border border-zinc-200/80 bg-white p-6 shadow-xl animate-in slide-up-fade duration-300 ease-out-soft dark:border-zinc-700 dark:bg-zinc-800",
            contentClassName
          )}
        >
          {children}
        </div>
      </DialogLabelContext.Provider>
    </div>,
    document.body
  );
}

function DialogHeader({ className, ...props }: React.ComponentProps<"div">) {
  return <div className={cn("flex flex-col gap-1.5 mb-5", className)} {...props} />;
}

function DialogTitle({ className, id, ...props }: React.ComponentProps<"h2">) {
  const ctx = React.useContext(DialogLabelContext);
  return <h2 id={id ?? ctx?.titleId} className={cn("text-lg font-semibold tracking-tight", className)} {...props} />;
}

function DialogDescription({ className, id, ...props }: React.ComponentProps<"p">) {
  const ctx = React.useContext(DialogLabelContext);
  return <p id={id ?? ctx?.descriptionId} className={cn("text-sm text-zinc-500 break-words", className)} {...props} />;
}

function DialogClose({ onClose }: { onClose: () => void }) {
  return (
    <button
      type="button"
      onClick={onClose}
      aria-label="Close"
      className="absolute right-4 top-4 rounded-md p-1 text-zinc-400 hover:text-zinc-700 hover:bg-zinc-100 dark:hover:text-zinc-200 dark:hover:bg-zinc-800 motion-safe:transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-950/30 dark:focus-visible:ring-zinc-300/30"
    >
      <X className="size-4" />
    </button>
  );
}

export { Dialog, DialogHeader, DialogTitle, DialogDescription, DialogClose };
