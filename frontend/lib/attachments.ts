import type { Turn, UploadedDocument } from "./api";

/** A file belongs to the first message after it was added. The server tells the agent by the same
 *  rule, so both mean the same files. */
export function splitFiles(files: UploadedDocument[], turns: Pick<Turn, "id" | "created_at">[]) {
  const sent = new Map<string, UploadedDocument[]>();
  const unsent: UploadedDocument[] = [];
  const inOrder = [...turns].sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at));
  for (const file of [...files].reverse()) {
    const turn = inOrder.find((t) => Date.parse(t.created_at) >= Date.parse(file.created_at));
    if (turn) sent.set(turn.id, [...(sent.get(turn.id) ?? []), file]);
    else unsent.push(file);
  }
  return { sent, unsent };
}
