import { sha256 } from "js-sha256";
import { apiFetch } from "./api";

export interface UploadRegisterPayload {
  scope: "global" | "workspace";
  workspaceId?: string;
  documentId?: string | null;
  documentName: string;
  mediaType: string;
  fileSize: number;
}

export interface UploadResult {
  alreadyCompleted: boolean;
  documentId?: string;
  versionId?: string;
}

interface RegisterResponse {
  documentId: string;
  versionId: string;
  upload: { uploadId: string; objectKey: string; chunkSize: number; partUrls: { partNumber: number; url: string }[] };
}

export async function uploadDocument(
  file: File,
  payload: UploadRegisterPayload,
  idempotencyKey: string,
): Promise<UploadResult> {
  let register: RegisterResponse;
  try {
    register = await apiFetch<RegisterResponse>("/document/register/init", {
      method: "POST",
      body: JSON.stringify(payload),
      headers: { "Idempotency-Key": idempotencyKey },
    });
  } catch (err) {
    if (err instanceof Error && err.message.includes("already completed")) {
      return { alreadyCompleted: true };
    }
    throw err;
  }

  const hasher = sha256.create();
  const chunkSize = register.upload.chunkSize * 1024 * 1024;
  const parts: { partNumber: number; etag: string }[] = [];
  for (const part of register.upload.partUrls) {
    const start = (part.partNumber - 1) * chunkSize;
    const end = Math.min(part.partNumber * chunkSize, file.size);
    const chunk = file.slice(start, end);
    hasher.update(await chunk.arrayBuffer());
    // R2 answers transient faults (e.g. 503 ServiceUnavailable, error
    // 10043) under load — retry the part with exponential backoff.
    let res: Response | null = null;
    for (let attempt = 1; attempt <= 3; attempt++) {
      try {
        res = await fetch(part.url, { method: "PUT", body: chunk });
      } catch {
        res = null; // network error — retryable, like a 5xx
      }
      if (res?.ok) break;
      const retryable = res === null || res.status >= 500;
      if (!retryable || attempt === 3) break;
      await new Promise((resolve) => setTimeout(resolve, attempt * 1000));
    }
    if (!res?.ok) {
      throw new Error(
        `Part ${part.partNumber} upload failed (${res ? `${res.status} ${res.statusText}`.trim() : "network error"})`
      );
    }
    // The ETag response header is only readable by JS when the bucket CORS
    // policy exposes it; when it isn't, send "" and the backend resolves
    // the authoritative ETag server-side via ListParts at completion.
    const etag = res.headers.get("ETag") ?? "";
    parts.push({ partNumber: part.partNumber, etag });
  }

  await apiFetch(`/document/register/${encodeURIComponent(register.versionId)}/complete`, {
    method: "POST",
    body: JSON.stringify({ uploadId: register.upload.uploadId, parts, hash: hasher.hex() }),
  });

  return { alreadyCompleted: false, documentId: register.documentId, versionId: register.versionId };
}
