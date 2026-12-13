"use client";

import { memo } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { cn } from "@/lib/utils";

/**
 * Markdown renderer for assistant answers: lists, tables, emphasis.
 * Styled to match the app's zinc palette in both light and dark mode.
 * Wrapped in a fixed max-width so tables inside narrow bubbles can scroll
 * instead of overflowing.
 *
 * The components map lives at module scope so streaming re-renders do not
 * rebuild it (or re-parse) on every chunk.
 */
const markdownComponents: Components = {
  p: ({ children }) => <p className="my-1.5 first:mt-0 last:mb-0">{children}</p>,
  ul: ({ children }) => (
    <ul className="my-1.5 list-disc space-y-1 pl-5 first:mt-0 last:mb-0">{children}</ul>
  ),
  ol: ({ children }) => (
    <ol className="my-1.5 list-decimal space-y-1 pl-5 first:mt-0 last:mb-0">{children}</ol>
  ),
  li: ({ children }) => <li className="pl-0.5">{children}</li>,
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  // Rendered as <p> (not <h1>) so answers never pollute page heading order.
  h1: ({ children }) => (
    <p className="mb-1.5 mt-2 text-base font-semibold first:mt-0">{children}</p>
  ),
  h2: ({ children }) => (
    <h2 className="mb-1.5 mt-2 text-sm font-semibold first:mt-0">{children}</h2>
  ),
  h3: ({ children }) => (
    <h3 className="mb-1 mt-1.5 text-sm font-semibold first:mt-0">{children}</h3>
  ),
  table: ({ children }) => (
    <div className="my-2 overflow-x-auto rounded-lg border border-zinc-200 dark:border-zinc-700">
      <table className="w-full border-collapse text-xs">{children}</table>
    </div>
  ),
  thead: ({ children }) => (
    <thead className="bg-zinc-100 dark:bg-zinc-800/70">{children}</thead>
  ),
  th: ({ children }) => (
    <th scope="col" className="border-b border-zinc-200 px-2.5 py-1.5 text-left font-semibold dark:border-zinc-700">
      {children}
    </th>
  ),
  td: ({ children }) => (
    <td className="border-b border-zinc-100 px-2.5 py-1.5 align-top last:border-b-0 dark:border-zinc-800/70">
      {children}
    </td>
  ),
  tr: ({ children }) => <tr>{children}</tr>,
  blockquote: ({ children }) => (
    <blockquote className="my-1.5 border-l-2 border-zinc-300 pl-3 text-zinc-600 dark:border-zinc-600 dark:text-zinc-400">
      {children}
    </blockquote>
  ),
  code: ({ children }) => (
    // Inline-code pill. Inside a <pre> the globals.css `.markdown-body pre code`
    // rule strips the pill and inherits the pre's light text — without it,
    // block commands rendered near-white text on this near-white pill.
    <code className="rounded bg-zinc-100 px-1 py-0.5 text-[0.85em] text-zinc-800 dark:bg-zinc-800/70 dark:text-zinc-100">
      {children}
    </code>
  ),
  pre: ({ children }) => (
    <pre className="my-1.5 overflow-x-auto rounded-lg bg-zinc-900 p-3 text-xs text-zinc-100 first:mt-0 last:mb-0">
      {children}
    </pre>
  ),
  a: ({ children, href }) => {
    const isExternal = !!href && /^https?:\/\//.test(href);
    return (
      <a
        href={href}
        target={isExternal ? "_blank" : undefined}
        rel={isExternal ? "noopener noreferrer" : undefined}
        className="text-zinc-950 underline underline-offset-2 dark:text-zinc-50"
      >
        {children}
      </a>
    );
  },
  img: ({ src, alt }) => (
    // eslint-disable-next-line @next/next/no-img-element -- markdown answers embed arbitrary remote images
    <img src={src} alt={alt ?? ""} loading="lazy" className="my-2 max-w-full rounded-lg" />
  ),
  hr: () => <hr className="my-2 border-zinc-200 dark:border-zinc-700" />,
};

export const Markdown = memo(function Markdown({
  children,
  className = "",
}: {
  children: string;
  className?: string;
}) {
  return (
    <div className={cn("markdown-body min-w-0", className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
        {children}
      </ReactMarkdown>
    </div>
  );
});
