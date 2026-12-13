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
    const res = await fetch(part.url, { method: "PUT", body: chunk });
    if (!res.ok) throw new Error(`Part ${part.partNumber} upload failed (${res.status})`);
    const etag = res.headers.get("ETag");
    if (!etag) throw new Error(`Part ${part.partNumber} upload returned no ETag`);
    parts.push({ partNumber: part.partNumber, etag });
  }

  await apiFetch(`/document/register/${encodeURIComponent(register.versionId)}/complete`, {
    method: "POST",
    body: JSON.stringify({ uploadId: register.upload.uploadId, parts, hash: hasher.hex() }),
  });

  return { alreadyCompleted: false, documentId: register.documentId, versionId: register.versionId };
}
