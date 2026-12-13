"use client";

import { createContext, useContext, useMemo, useRef, useState, useCallback, useEffect, ReactNode } from "react";
import { createPortal } from "react-dom";
import { X, CheckCircle, AlertCircle, Info, AlertTriangle } from "lucide-react";
import { cn } from "@/lib/utils";

export type ToastType = "success" | "error" | "warning" | "info";

export interface Toast {
  id: string;
  type: ToastType;
  title: string;
  message?: string;
  duration?: number;
}

interface ToastContextType {
  toasts: Toast[];
  toast: (toast: Omit<Toast, "id">) => string;
  dismiss: (id: string) => void;
  dismissAll: () => void;
}

const ToastContext = createContext<ToastContextType | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);

  const toast = useCallback((newToast: Omit<Toast, "id">) => {
    const id = crypto.randomUUID();
    const duration = newToast.duration ?? (newToast.type === "error" ? 8000 : 5000);
    setToasts((prev) => [...prev, { ...newToast, id, duration }]);
    return id;
  }, []);

  const dismiss = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const dismissAll = useCallback(() => {
    setToasts([]);
  }, []);

  const value = useMemo(
    () => ({ toasts, toast, dismiss, dismissAll }),
    [toasts, toast, dismiss, dismissAll]
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <ToastContainer toasts={toasts} onDismiss={dismiss} />
    </ToastContext.Provider>
  );
}

export function useToast() {
  const context = useContext(ToastContext);
  if (!context) {
    throw new Error("useToast must be used within a ToastProvider");
  }
  return context;
}

function ToastContainer({ toasts, onDismiss }: { toasts: Toast[]; onDismiss: (id: string) => void }) {
  if (typeof document === "undefined" || toasts.length === 0) return null;

  return createPortal(
    <div
      className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 w-96 max-w-[calc(100vw-2rem)] pointer-events-none"
      // No aria-live here: each toast is role="alert", which announces itself.
    >
      {toasts.map((t) => (
        <ToastItem key={t.id} toast={t} onDismiss={onDismiss} />
      ))}
    </div>,
    document.body
  );
}

function ToastItem({ toast, onDismiss }: { toast: Toast; onDismiss: (id: string) => void }) {
  const icons = {
    success: CheckCircle,
    error: AlertCircle,
    warning: AlertTriangle,
    info: Info,
  };
  const Icon = icons[toast.type];

  // Auto-dismiss after the toast's duration (default 5s, 8s for errors;
  // duration <= 0 means "stay until dismissed"). Hover/focus pauses the
  // countdown (and the progress bar) with its remaining time preserved.
  const autoDismiss = toast.duration !== undefined && toast.duration > 0;
  const [paused, setPaused] = useState(false);
  const startedRef = useRef(0);
  const remainingRef = useRef(toast.duration ?? 0);
  useEffect(() => {
    if (!autoDismiss || !toast.duration || paused) return;
    startedRef.current = Date.now();
    const timer = setTimeout(() => onDismiss(toast.id), remainingRef.current);
    return () => {
      clearTimeout(timer);
      remainingRef.current = Math.max(
        0,
        remainingRef.current - (Date.now() - startedRef.current)
      );
    };
  }, [toast.id, toast.duration, autoDismiss, onDismiss, paused]);

  const baseStyles = "relative overflow-hidden flex items-start gap-3 p-4 rounded-xl border shadow-lg backdrop-blur-sm pointer-events-auto animate-in slide-in-from-right duration-300 ease-out";
  const typeStyles = {
    success: "bg-emerald-50 border-emerald-200 text-emerald-900 dark:bg-emerald-950/60 dark:border-emerald-800 dark:text-emerald-100",
    error: "bg-red-50 border-red-200 text-red-900 dark:bg-red-950/60 dark:border-red-800 dark:text-red-100",
    warning: "bg-amber-50 border-amber-200 text-amber-900 dark:bg-amber-950/60 dark:border-amber-800 dark:text-amber-100",
    info: "bg-sky-50 border-sky-200 text-sky-900 dark:bg-sky-950/30 dark:border-sky-800 dark:text-sky-100",
  };

  return (
    <div
      className={cn(baseStyles, typeStyles[toast.type])}
      role="alert"
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocusCapture={() => setPaused(true)}
      onBlurCapture={() => setPaused(false)}
    >
      {autoDismiss && (
        <span
          aria-hidden="true"
          className="toast-timer-bar absolute bottom-0 left-0 h-0.5 w-full origin-left bg-current opacity-30"
          style={{
            animation: `toast-timer ${toast.duration}ms linear forwards`,
            animationPlayState: paused ? "paused" : "running",
          }}
        />
      )}
      <Icon className="size-5 shrink-0 mt-0.5" aria-hidden="true" />
      <div className="flex-1 min-w-0">
        <p className="font-medium">{toast.title}</p>
        {toast.message && <p className="mt-1 text-sm opacity-80">{toast.message}</p>}
      </div>
      <button
        type="button"
        onClick={() => onDismiss(toast.id)}
        className="shrink-0 cursor-pointer rounded-md p-1 opacity-50 transition-opacity hover:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-current"
        aria-label="Dismiss"
      >
        <X className="size-4" />
      </button>
    </div>
  );
}

// Convenience helpers
export function useToastHelpers() {
  const { toast, dismiss, dismissAll } = useToast();
  return useMemo(
    () => ({
      success: (title: string, message?: string, duration?: number) =>
        toast({ type: "success", title, message, duration }),
      error: (title: string, message?: string, duration?: number) =>
        toast({ type: "error", title, message, duration }),
      warning: (title: string, message?: string, duration?: number) =>
        toast({ type: "warning", title, message, duration }),
      info: (title: string, message?: string, duration?: number) =>
        toast({ type: "info", title, message, duration }),
      dismiss,
      dismissAll,
    }),
    [toast, dismiss, dismissAll]
  );
}