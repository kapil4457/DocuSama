import { FileText } from "lucide-react";
import { buttonClassName } from "@/components/ui/button";
import Link from "next/link";

export const metadata = {
  title: "Page not found",
};

export default function NotFound() {
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col items-center justify-center px-4 py-24 text-center">
      <FileText className="size-10 text-zinc-300 dark:text-zinc-600" aria-hidden />
      <h1 className="mt-4 text-xl font-semibold tracking-tight">Page not found</h1>
      <p className="mt-2 max-w-md text-sm text-zinc-500">
        The page you&apos;re looking for doesn&apos;t exist or may have moved.
      </p>
      <Link href="/" className={buttonClassName({ className: "mt-6" })}>
        Go home
      </Link>
    </main>
  );
}
