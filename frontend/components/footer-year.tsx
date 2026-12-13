"use client";

/** Client-side current year: the footer prerenders statically, so the year
 * is only computed on the client. suppressHydrationWarning absorbs the
 * (year-only) difference between the prerendered and hydrated markup. */
export function FooterYear() {
  return (
    <span suppressHydrationWarning>
      {typeof window === "undefined" ? "" : new Date().getFullYear()}
    </span>
  );
}
