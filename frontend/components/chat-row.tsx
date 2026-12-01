"use client";

import { useState } from "react";

import { ChatMenu } from "./chat-menu";
import { api, type Conversation } from "@/lib/api";
import { keys, queryClient } from "@/lib/query-client";
import { useLiveIn } from "@/store/chat-store";

type Props = {
  chat: Conversation;
  current: boolean;
  onOpen: () => void;
  onDeleted: () => void;
};

/** A chat in the list, with a menu to rename or delete it. */
export function ChatRow({ chat, current, onOpen, onDeleted }: Props) {
  const [mode, setMode] = useState<"view" | "rename">("view");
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
          <ChatMenu
            title={chat.title ?? "this chat"}
            answering={answering}
            working={working}
            current={current}
            onRename={() => setMode("rename")}
            onDelete={remove}
          />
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
