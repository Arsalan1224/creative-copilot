"use client";

import { useQuery } from "@tanstack/react-query";
import { FileText, Film, X } from "lucide-react";
import { useEffect, useState } from "react";

import { Caption, FileCard, SMALL, Working } from "./attachments";
import { api, type Turn } from "@/lib/api";
import { splitFiles } from "@/lib/attachments";
import { describePending, isWaiting, type PendingUpload } from "@/lib/files";
import { keys } from "@/lib/query-client";
import { isVideo } from "@/lib/text";
import { useChat, useLiveTurn } from "@/store/chat-store";

const POLL_MS = 500;
const GIVE_UP_MS = 5 * 60_000;

/** Files that will go with the next message. Also keeps the state of all files up to date. */
export function NewFiles({ turns }: { turns: Turn[] }) {
  const id = useChat((s) => s.conversationId);
  const pending = useChat((s) => s.pending);
  const dismiss = useChat((s) => s.dismissUpload);
  const live = useLiveTurn();
  const [gaveUp, setGaveUp] = useState(false);

  const documents = useQuery({
    queryKey: keys.uploads(id ?? ""),
    queryFn: () => api.listUploads(id!),
    enabled: id !== null,
    refetchInterval: ({ state }) => (!gaveUp && state.data?.some(isWaiting) ? POLL_MS : false),
  });
  const all = (id && documents.data) || [];
  const files = splitFiles(all, turns).unsent.filter((file) => !live?.files.includes(file.id));
  const waiting = all.some(isWaiting);

  useEffect(() => {
    setGaveUp(false);
    if (!waiting) return;
    const timer = setTimeout(() => setGaveUp(true), GIVE_UP_MS);
    return () => clearTimeout(timer);
  }, [waiting, id, all.length]);

  if (files.length + pending.length === 0 && !gaveUp && !documents.isError) return null;

  return (
    <div className="mb-2 max-h-64 overflow-y-auto">
      <ul className="flex flex-wrap gap-2" aria-label="New files">
        {id &&
          files.map((file) => (
            <FileCard key={file.id} conversationId={id} file={file} gaveUp={gaveUp} />
          ))}
        {pending.map((file) => (
          <PendingCard key={file.key} file={file} onDismiss={() => dismiss(file.key)} />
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

/** A file that is being sent, or that could not be. */
function PendingCard({ file, onDismiss }: { file: PendingUpload; onDismiss: () => void }) {
  const Icon = isVideo(file.name) ? Film : FileText;
  const shown = describePending(file);
  return (
    <li>
      <div className={`relative overflow-hidden rounded-2xl border border-line bg-hover ${SMALL}`}>
        <div className="grid size-full place-items-center pb-8">
          <Icon size={28} className="text-soft" />
        </div>
        {shown.state === "waiting" && <Working label={shown.label} />}
        <Caption name={file.name} {...shown} />
        {file.error && (
          <button
            aria-label={`Remove ${file.name}`}
            onClick={onDismiss}
            className="absolute top-1.5 right-1.5 rounded-full bg-black/55 p-1 text-white hover:bg-black/75"
          >
            <X size={13} />
          </button>
        )}
      </div>
      {file.error && (
        <p role="alert" className="mt-1 max-w-44 text-xs text-bad">
          {file.error}
        </p>
      )}
    </li>
  );
}
