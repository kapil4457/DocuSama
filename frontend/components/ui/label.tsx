import * as React from "react";
import { cn } from "@/lib/utils";

export function Label({
  className,
  ref,
  ...props
}: React.ComponentProps<"label"> & { ref?: React.Ref<HTMLLabelElement> }) {
  return (
    <label
      ref={ref}
      className={cn(
        "text-[13px] font-medium leading-none text-zinc-700 dark:text-zinc-300 select-none",
        className
      )}
      {...props}
    />
  );
}
