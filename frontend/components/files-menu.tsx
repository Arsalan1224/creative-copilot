"use client";

import { useQuery } from "@tanstack/react-query";
import { Paperclip, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api, type UploadedDocument } from "@/lib/api";
import { describeFile } from "@/lib/files";
import { keys, queryClient } from "@/lib/query-client";
import { useChat, useLiveIn } from "@/store/chat-store";

/** All files of the open chat, and a way to remove them. */
export function FilesMenu() {
  const id = useChat((s) => s.conversationId);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const files = useQuery({
    queryKey: keys.uploads(id ?? ""),
    queryFn: () => api.listUploads(id!),
    enabled: id !== null,
  });

  useEffect(() => setOpen(false), [id]);
  useEffect(() => {
    if (!open) return;
    const close = (event: Event) => {
      if (event instanceof KeyboardEvent ? event.key === "Escape" : !box.current?.contains(event.target as Node))
        setOpen(false);
    };
    addEventListener("mousedown", close);
    addEventListener("keydown", close);
    return () => {
      removeEventListener("mousedown", close);
      removeEventListener("keydown", close);
    };
  }, [open]);

  if (!id || !files.data?.length) return null;
  return (
    <div ref={box} className="relative">
      <button
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex items-center gap-2 rounded-xl border border-line px-3 py-2 text-sm text-soft hover:bg-hover"
      >
        <Paperclip size={15} /> Files in this chat
        <span className="font-semibold text-ink">{files.data.length}</span>
      </button>
      {open && (
        <ul className="absolute left-0 z-30 mt-2 max-h-96 w-80 max-w-[85vw] overflow-y-auto rounded-xl border border-line bg-page p-2 shadow-lg">
          {files.data.map((file) => (
            <FileRow key={file.id} conversationId={id} file={file} />
          ))}
        </ul>
      )}
    </div>
  );
}

function FileRow({ conversationId, file }: { conversationId: string; file: UploadedDocument }) {
  const [asking, setAsking] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const answering = useLiveIn(conversationId);
  const { label, detail } = describeFile(file);

  const remove = async () => {
    try {
      await api.removeFile(conversationId, file.id);
      useChat.getState().openSource(null);
      queryClient.removeQueries({ queryKey: ["source", conversationId] });
      queryClient.invalidateQueries({ queryKey: keys.uploads(conversationId) });
    } catch (error) {
      setProblem((error as Error).message);
      setAsking(false);
    }
  };

  return (
    <li className="rounded-lg px-2 py-1.5 text-sm hover:bg-hover">
      <div className="flex items-center gap-2">
        <div className="min-w-0 flex-1">
          <p className="truncate" title={file.filename}>
            {file.filename}
          </p>
          <p className="text-xs text-soft">{[label, detail].filter(Boolean).join(" · ")}</p>
        </div>
        <button
          aria-label={`Remove ${file.filename} from this chat`}
          title={answering ? "Stop the answer first" : "Remove from this chat"}
          disabled={answering}
          onClick={() => setAsking(true)}
          className="rounded-md p-1.5 text-soft hover:bg-line hover:text-ink disabled:opacity-40"
        >
          <Trash2 size={14} />
        </button>
      </div>
      {asking && (
        <p className="mt-1 flex gap-3 text-xs">
          Remove it from this chat?
          <button className="font-medium text-bad" onClick={remove}>
            Remove
          </button>
          <button autoFocus className="font-medium text-soft" onClick={() => setAsking(false)}>
            Cancel
          </button>
        </p>
      )}
      {problem && (
        <p role="alert" className="mt-1 text-xs text-bad">
          {problem}
        </p>
      )}
    </li>
  );
}
