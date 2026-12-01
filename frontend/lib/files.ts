import type { UploadedDocument } from "./api";

/** How a file is shown. `progress` is a percentage, while there is something to wait for. */
export type FileState = {
  state: "good" | "waiting" | "bad" | "warn";
  label: string;
  detail: string | null;
  progress?: number;
};

/** A file that is being sent, or that could not be. */
export type PendingUpload = { key: string; name: string; sent: number; error: string | null };

export const isWaiting = (file: UploadedDocument) =>
  file.status === "queued" || file.status === "processing";

// Sending the bytes is the first half; the steps on the server share the second.
const STAGES: Record<string, { label: string; progress: number }> = {
  reading: { label: "Reading", progress: 65 },
  "watching the video": { label: "Watching the video", progress: 65 },
  saving: { label: "Saving", progress: 95 },
};

const WAITING = { label: "Waiting", progress: 55 };

/** "embedding 20/64" means that 20 of 64 passages are done. */
function embedding(stage: string | null) {
  const [, done, total] = stage?.match(/^embedding (\d+)\/(\d+)$/) ?? [];
  if (!total) return null;
  return {
    label: `Creating embeddings ${done} of ${total}`,
    progress: 65 + (30 * Number(done)) / Number(total),
  };
}

export function describePending({ sent, error }: PendingUpload): FileState {
  if (error) return { state: "bad", label: "Not uploaded", detail: error };
  const percent = Math.round(sent * 100);
  return {
    state: "waiting",
    label: percent < 100 ? `Uploading ${percent}%` : "Uploaded",
    detail: null,
    progress: percent / 2,
  };
}

export function describeFile(file: UploadedDocument, gaveUp = false): FileState {
  switch (file.status) {
    case "ready": {
      const count = file.chunk_count ?? 0;
      const label = `Ready · ${count} ${count === 1 ? "passage" : "passages"}`;
      return { state: file.warning ? "warn" : "good", label, detail: file.warning };
    }
    case "failed":
      return { state: "bad", label: "Failed", detail: file.error };
    default: {
      const stage = embedding(file.stage) ?? STAGES[file.stage ?? ""] ?? WAITING;
      return gaveUp
        ? { state: "warn", label: stage.label, detail: null }
        : { state: "waiting", label: stage.label, detail: null, progress: stage.progress };
    }
  }
}
