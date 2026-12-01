"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { FileChip } from "./file-chip";
import { api, type UploadedDocument } from "@/lib/api";
import { describeFile, describePending, isWaiting } from "@/lib/files";
import { keys } from "@/lib/query-client";
import { useChat, useLiveIn, useLiveTurn } from "@/store/chat-store";

const POLL_MS = 500;
const GIVE_UP_MS = 5 * 60_000;

/** Files that need attention: new since the last question, in progress, or failed.
 *  The chat's other files are in the menu at the top. */
export function FileList({ lastQuestionAt }: { lastQuestionAt?: string }) {
  const id = useChat((s) => s.conversationId);
  const pending = useChat((s) => s.pending);
  const dismiss = useChat((s) => s.dismissUpload);
  const live = useLiveTurn();
  const answering = useLiveIn(id ?? "");
  const [gaveUp, setGaveUp] = useState(false);

  const documents = useQuery({
    queryKey: keys.uploads(id ?? ""),
    queryFn: () => api.listUploads(id!),
    enabled: id !== null,
    refetchInterval: ({ state }) => (!gaveUp && state.data?.some(isWaiting) ? POLL_MS : false),
  });
  const all = (id && documents.data) || [];
  const isNew = (file: UploadedDocument) =>
    !live && (!lastQuestionAt || Date.parse(file.created_at) > Date.parse(lastQuestionAt));
  const files = all.filter((file) => file.status !== "ready" || isNew(file));
  const waiting = all.some(isWaiting);

  useEffect(() => {
    setGaveUp(false);
    if (!waiting) return;
    const timer = setTimeout(() => setGaveUp(true), GIVE_UP_MS);
    return () => clearTimeout(timer);
  }, [waiting, id, all.length]);

  if (files.length + pending.length === 0 && !documents.isError) return null;

  return (
    <div className="mb-2 max-h-40 overflow-y-auto">
      <ul className="flex flex-wrap gap-2" aria-label="New files">
        {files.map((file) => (
          <UploadedChip key={file.id} file={file} gaveUp={gaveUp} answering={answering} />
        ))}
        {pending.map((file) => (
          <FileChip
            key={file.key}
            name={file.name}
            {...describePending(file)}
            onRemove={file.error ? () => dismiss(file.key) : undefined}
          />
        ))}
      </ul>
      {(gaveUp || documents.isError) && id && (
        <p className="mt-2 text-sm text-soft">
          {gaveUp
            ? "Processing is taking longer than usual."
            : "The state of the files can't be read right now."}{" "}
          <button
            className="text-accent underline"
            onClick={() => {
              setGaveUp(false);
              documents.refetch();
            }}
          >
            Check again
          </button>
        </p>
      )}
    </div>
  );
}

type ChipProps = { file: UploadedDocument; gaveUp: boolean; answering: boolean };

/** Can't be removed while the chat answers: the answer may be using it. */
function UploadedChip({ file, gaveUp, answering }: ChipProps) {
  const [removing, setRemoving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const removeFile = useChat((s) => s.removeFile);

  const remove = async () => {
    setRemoving(true);
    setProblem(null);
    try {
      await removeFile(file.id);
    } catch (error) {
      setProblem((error as Error).message);
      setRemoving(false);
    }
  };

  const shown = describeFile(file, gaveUp);
  return (
    <FileChip
      name={file.filename}
      {...shown}
      {...(problem && { state: "bad" as const, detail: problem })}
      removing={removing}
      onRemove={answering ? undefined : remove}
    />
  );
}
