/** Single source for the backend base URL (previously re-derived in four
 *  files, each with its own localhost fallback). Trailing slashes are
 *  stripped so env values with or without one produce identical URLs. */
export const API_BASE = (
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"
).replace(/\/+$/, "");
