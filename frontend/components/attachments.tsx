"use client";

import { useQuery } from "@tanstack/react-query";
import { Check, CircleAlert, LoaderCircle, X } from "lucide-react";
import { useState } from "react";

import { Thumbnail } from "./thumbnail";
import { api, type Turn, type UploadedDocument } from "@/lib/api";
import { splitFiles } from "@/lib/attachments";
import { describeFile, type FileState } from "@/lib/files";
import { openOriginal } from "@/lib/open-file";
import { keys } from "@/lib/query-client";
import { isVideo } from "@/lib/text";
import { useChat, useLiveIn } from "@/store/chat-store";

const COLORS = { good: "text-soft", waiting: "text-soft", bad: "text-bad", warn: "text-warn" };

/** The files of the open chat, by the message they were sent with. */
export function useAttachments(turns: Turn[]) {
  const id = useChat((s) => s.conversationId);
  const documents = useQuery({
    queryKey: keys.uploads(id ?? ""),
    queryFn: () => api.listUploads(id!),
    enabled: id !== null,
  });
  const all = (id && documents.data) || [];
  const { sent } = splitFiles(all, turns);
  return {
    of: (turnId: string) => sent.get(turnId) ?? [],
    byId: (ids: string[]) => [...all].reverse().filter((file) => ids.includes(file.id)),
  };
}

/** Above the question, on its side. */
export function MessageFiles({ files }: { files: UploadedDocument[] }) {
  const id = useChat((s) => s.conversationId);
  if (!id || files.length === 0) return null;
  return (
    <ul aria-label="Files sent with this message" className="flex flex-wrap justify-end gap-3">
      {files.map((file) => (
        <FileCard key={file.id} conversationId={id} file={file} large />
      ))}
    </ul>
  );
}

type CardProps = {
  conversationId: string;
  file: UploadedDocument;
  large?: boolean;
  gaveUp?: boolean;
};

/** A picture of the file. A click opens it. It can't be removed while the chat answers: the
 *  answer may be using it. */
export function FileCard({ conversationId, file, large = false, gaveUp = false }: CardProps) {
  const [asking, setAsking] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const answering = useLiveIn(conversationId);
  const shown = describeFile(file, gaveUp);

  const run = (action: () => Promise<void>) => {
    setProblem(null);
    action().catch((error: Error) => {
      setProblem(error.message);
      setRemoving(false);
    });
  };
  const remove = () => {
    setAsking(false);
    setRemoving(true);
    run(() => useChat.getState().removeFile(file.id));
  };

  return (
    <li className={large ? "max-w-full" : ""}>
      <div
        className={`group relative overflow-hidden rounded-2xl border border-line bg-panel ${size(file.filename, large)} ${removing ? "opacity-50" : ""}`}
      >
        <button
          className="block size-full cursor-pointer"
          aria-label={`Open ${file.filename}`}
          title={file.filename}
          onClick={() => run(() => openOriginal(conversationId, file.id))}
        >
          <Thumbnail conversationId={conversationId} documentId={file.id} filename={file.filename} />
        </button>
        {shown.state === "waiting" && <Working label={shown.label} uploaded large={large} />}
        <Caption name={file.filename} {...shown} showReady={!large} />
        {!answering && !removing && (
          <button
            aria-label={`Remove ${file.filename} from this chat`}
            title="Remove from this chat"
            onClick={() => setAsking(true)}
            className="absolute top-1.5 right-1.5 rounded-full bg-black/55 p-1 text-white opacity-0 group-hover:opacity-100 hover:bg-black/75 focus-visible:opacity-100 pointer-coarse:opacity-100"
          >
            <X size={13} />
          </button>
        )}
        {asking && !answering && (
          <div className="absolute inset-0 grid place-content-center gap-2 bg-page/95 p-2 text-center text-xs">
            Remove it from this chat?
            <span className="flex justify-center gap-3">
              <button className="font-medium text-bad" onClick={remove}>
                Remove
              </button>
              <button autoFocus className="font-medium text-soft" onClick={() => setAsking(false)}>
                Cancel
              </button>
            </span>
          </div>
        )}
      </div>
      {(problem ?? shown.detail) && (
        <p
          role={problem ? "alert" : undefined}
          className={`mt-1 text-xs ${large ? "max-w-80" : "max-w-44"} ${problem ? "text-bad" : COLORS[shown.state]}`}
        >
          {problem ?? shown.detail}
        </p>
      )}
    </li>
  );
}

/** Over the picture of a file, which is blurred for as long as there is something to wait for. */
export function Working(props: { label: string; uploaded?: boolean; large?: boolean }) {
  return (
    <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center gap-1 bg-page/65 px-1 pb-7 text-center backdrop-blur-sm dark:bg-page/80">
      <LoaderCircle size={props.large ? 40 : 28} className="animate-spin text-accent" />
      {props.uploaded && (
        <p className="flex items-center gap-1 text-[0.7rem] text-good">
          <Check size={12} /> Uploaded
        </p>
      )}
      <p className="text-[0.7rem] leading-tight font-medium">{props.label}</p>
    </div>
  );
}

/** The name, and how it went. What is going on meanwhile is shown over the picture. */
export function Caption(props: FileState & { name: string; showReady?: boolean }) {
  const { name, state, label, progress, showReady } = props;
  return (
    <div className="pointer-events-none absolute inset-x-0 bottom-0 border-t border-line bg-panel px-2.5 py-1.5 text-left">
      <p className="truncate text-xs font-medium">{name}</p>
      {(state === "bad" || (state === "good" && showReady)) && (
        <p
          className={`flex items-center gap-1 text-[0.7rem] ${state === "bad" ? "text-bad" : "text-good"}`}
        >
          {state === "bad" ? (
            <CircleAlert size={11} className="shrink-0" />
          ) : (
            <Check size={12} className="shrink-0" />
          )}
          <span className="truncate">{label}</span>
        </p>
      )}
      {progress !== undefined && (
        <div
          role="progressbar"
          aria-label={`${name}: ${label}`}
          aria-valuenow={Math.round(progress)}
          className="absolute inset-x-0 bottom-0 h-1 bg-line"
        >
          <div
            className="h-full bg-accent transition-[width] duration-300"
            style={{ width: `${progress}%` }}
          />
        </div>
      )}
    </div>
  );
}

export const SMALL = "h-32 w-44";

function size(filename: string, large: boolean): string {
  if (!large) return SMALL;
  return isVideo(filename) ? "h-48 w-80 max-w-full" : "h-64 w-52 max-w-full";
}
