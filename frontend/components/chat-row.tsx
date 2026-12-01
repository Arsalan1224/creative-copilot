"use client";

import { Pencil, Trash2 } from "lucide-react";
import { useState } from "react";

import { api, type Conversation } from "@/lib/api";
import { keys, queryClient } from "@/lib/query-client";
import { useLiveIn } from "@/store/chat-store";

type Props = {
  chat: Conversation;
  current: boolean;
  onOpen: () => void;
  onDeleted: () => void;
};

const ICON =
  "rounded-md p-1.5 text-soft hover:bg-line hover:text-ink disabled:pointer-events-none disabled:opacity-40";

/** A chat in the list, with rename and delete. */
export function ChatRow({ chat, current, onOpen, onDeleted }: Props) {
  const [mode, setMode] = useState<"view" | "rename" | "delete">("view");
  const [problem, setProblem] = useState<string | null>(null);
  const [working, setWorking] = useState(false);
  const answering = useLiveIn(chat.id);

  /** Runs a change; on failure the row says why. */
  const change = async (action: () => Promise<unknown>) => {
    setWorking(true);
    setProblem(null);
    try {
      await action();
      setMode("view");
    } catch (error) {
      setProblem((error as Error).message);
    } finally {
      setWorking(false);
    }
  };

  const rename = (title: string) => {
    const name = title.trim();
    if (!name || name === chat.title) return setMode("view");
    change(async () => {
      const renamed = await api.renameConversation(chat.id, name);
      queryClient.setQueryData<Conversation[]>(keys.conversations, (old) =>
        old?.map((other) => (other.id === chat.id ? { ...other, title: renamed.title } : other)),
      );
    });
  };

  const remove = () =>
    change(async () => {
      await api.deleteConversation(chat.id);
      onDeleted();
      queryClient.removeQueries({ queryKey: keys.conversation(chat.id) });
      queryClient.removeQueries({ queryKey: keys.uploads(chat.id) });
      queryClient.setQueryData<Conversation[]>(keys.conversations, (old) =>
        old?.filter((other) => other.id !== chat.id),
      );
    });

  return (
    <div className={`group rounded-lg ${current ? "bg-hover" : "hover:bg-hover"}`}>
      {mode === "rename" ? (
        <input
          autoFocus
          defaultValue={chat.title ?? ""}
          maxLength={60}
          disabled={working}
          aria-label="New name"
          onFocus={(event) => event.target.select()}
          onBlur={(event) => rename(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") event.currentTarget.blur();
            if (event.key === "Escape") setMode("view");
          }}
          className="w-full rounded-lg border border-accent bg-page px-2.5 py-1.5"
        />
      ) : mode === "delete" ? (
        <div className="px-2.5 py-2">
          <p>Delete this chat and its files?</p>
          <div className="mt-1.5 flex gap-4 font-medium">
            <button className="text-bad" disabled={working} onClick={remove}>
              Delete
            </button>
            <button autoFocus className="text-soft" onClick={() => setMode("view")}>
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <div className="flex items-center">
          <button
            onClick={onOpen}
            aria-current={current ? "page" : undefined}
            title={chat.title ?? undefined}
            className="min-w-0 flex-1 truncate rounded-lg px-2.5 py-2 text-left aria-[current]:font-medium"
          >
            {chat.title}
          </button>
          <div
            className={`flex shrink-0 pr-1 focus-within:opacity-100 group-hover:opacity-100 pointer-coarse:opacity-100 ${current ? "" : "opacity-0"}`}
          >
            <button
              className={ICON}
              aria-label={`Rename ${chat.title}`}
              title="Rename"
              onClick={() => setMode("rename")}
            >
              <Pencil size={14} />
            </button>
            <button
              className={ICON}
              aria-label={`Delete ${chat.title}`}
              title={answering ? "Stop the answer first" : "Delete"}
              disabled={answering}
              onClick={() => setMode("delete")}
            >
              <Trash2 size={14} />
            </button>
          </div>
        </div>
      )}
      {problem && (
        <p role="alert" className="px-2.5 pb-2 text-xs text-bad">
          {problem}
        </p>
      )}
    </div>
  );
}
