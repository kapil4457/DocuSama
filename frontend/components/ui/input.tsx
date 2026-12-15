import * as React from "react";
import { cn } from "@/lib/utils";

export function Input({
  className,
  type,
  ref,
  ...props
}: React.ComponentProps<"input"> & { ref?: React.Ref<HTMLInputElement> }) {
  return (
    <input
      ref={ref}
      type={type}
      className={cn(
        "flex h-10 w-full rounded-lg border border-zinc-200 bg-white px-3.5 py-2 text-sm text-zinc-950 shadow-xs motion-safe:transition-colors dark:bg-zinc-800/60 dark:text-zinc-50",
        "placeholder:text-zinc-500",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-950/25 focus-visible:border-zinc-400",
        "disabled:cursor-not-allowed disabled:opacity-50",
        "dark:border-zinc-800/60 dark:placeholder:text-zinc-400 dark:focus-visible:ring-zinc-300/25 dark:focus-visible:border-zinc-600",
        className
      )}
      {...props}
    />
  );
}
