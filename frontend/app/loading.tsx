import { Loader2 } from "lucide-react";

export default function Loading() {
  return (
    <main className="flex flex-1 items-center justify-center px-4 py-24">
      <Loader2 className="size-6 animate-spin text-zinc-400" aria-hidden />
      <span className="sr-only" role="status">
        Loading…
      </span>
    </main>
  );
}
