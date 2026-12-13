"use client";

import Link from "next/link";
import { Button, buttonClassName } from "@/components/ui/button";

export default function ErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col items-center justify-center px-4 py-24 text-center">
      <h1 className="text-xl font-semibold tracking-tight">Something went wrong</h1>
      <p role="alert" className="mt-2 max-w-md text-sm text-zinc-500">
        {error.message || "An unexpected error occurred. Please try again."}
      </p>
      <div className="mt-6 flex flex-wrap justify-center gap-2">
        <Button onClick={reset} className="cursor-pointer">
          Try again
        </Button>
        <Link href="/" className={buttonClassName({ variant: "outline" })}>
          Go home
        </Link>
      </div>
    </main>
  );
}
