/** Small upload helpers split out of lib/upload so importing them does
 *  not pull the sha256 implementation into the initial bundle. */

export function createUploadKeyTracker() {
  // Memoized per file (name + size), NOT a single slot: a batch upload
  // that partially fails must reuse the original idempotency key for
  // each already-succeeded file on retry, or the backend registers the
  // same bytes again as brand-new documents/versions.
  let keys = new Map<string, string>();
  return {
    keyFor(file: File): string {
      const id = `${file.name}:${file.size}`;
      const existing = keys.get(id);
      if (existing) return existing;
      const key = crypto.randomUUID();
      keys.set(id, key);
      return key;
    },
    reset() {
      keys = new Map();
    },
  };
}

export function mediaTypeFor(filename: string): string {
  const ext = filename.split(".").pop()?.toLowerCase() ?? "";
  const map: Record<string, string> = {
    pdf: "pdf", docx: "docx", txt: "txt", md: "md", png: "png", html: "html",
    csv: "csv", xlsx: "xlsx", pptx: "pptx",
  };
  // Unknown extensions keep their extension so the server rejects them
  // visibly instead of the file being silently mislabelled as text.
  return map[ext] ?? (ext || "txt");
}

/** Extensions accepted by the upload dialogs (mirrors the file inputs). */
export const ACCEPTED_EXTENSIONS = ["pdf", "docx", "txt", "md", "png", "html", "csv", "xlsx", "pptx"];
