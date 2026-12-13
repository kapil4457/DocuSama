/** Small upload helpers split out of lib/upload so importing them does
 *  not pull the sha256 implementation into the initial bundle. */

export function createUploadKeyTracker() {
  let current: { name: string; size: number; key: string } | null = null;
  return {
    keyFor(file: File): string {
      if (current && current.name === file.name && current.size === file.size) return current.key;
      const key = crypto.randomUUID();
      current = { name: file.name, size: file.size, key };
      return key;
    },
    reset() {
      current = null;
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
