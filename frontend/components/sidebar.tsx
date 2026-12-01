"use client";

import { useQuery } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { useEffect, useState } from "react";

import { ChatRow } from "./chat-row";
import { Logo } from "./logo";
import { SearchChats } from "./search-dialog";
import { api } from "@/lib/api";
import { keys } from "@/lib/query-client";
import { useChat } from "@/store/chat-store";

const SLOW_MS = 3000;

export function Sidebar({ open, onClose }: { open: boolean; onClose: () => void }) {
  const chats = useQuery({ queryKey: keys.conversations, queryFn: api.listConversations });
  const current = useChat((s) => s.conversationId);
  const openChat = useChat((s) => s.open);
  const slow = useSlow(chats.isFetching && !chats.data);

  const go = (id: string | null) => {
    history.pushState(null, "", id ? `?c=${id}` : location.pathname);
    openChat(id);
    onClose();
  };

  return (
    <>
      {open && <div className="fixed inset-0 z-20 bg-black/40 lg:hidden" onClick={onClose} />}
      <aside
        className={`fixed inset-y-0 left-0 z-30 flex w-72 shrink-0 flex-col border-r border-line bg-panel transition-transform lg:static lg:translate-x-0 ${
          open ? "translate-x-0" : "invisible -translate-x-full lg:visible"
        }`}
      >
        <div className="flex items-center gap-3 p-4 pt-5">
          <Logo size={34} />
          <span className="text-[17px] font-semibold">Creative Copilot</span>
          <button
            className="ml-auto rounded-lg p-1.5 text-soft hover:bg-hover lg:hidden"
            aria-label="Close the list of chats"
            onClick={onClose}
          >
            <X size={18} />
          </button>
        </div>
        <div className="px-4 pt-1">
          <button
            onClick={() => go(null)}
            className="flex w-full items-center gap-3 rounded-xl border border-line bg-page px-4 py-2.5 font-medium hover:bg-hover"
          >
            <Plus size={18} /> New chat
          </button>
          <SearchChats onOpen={go} />
        </div>
        <h2 className="px-5 pt-6 pb-2 text-xs font-semibold tracking-wide text-soft uppercase">
          Recent
        </h2>
        <nav className="min-h-0 flex-1 overflow-y-auto px-3 pb-4 text-sm" aria-label="Recent chats">
          {chats.data?.map((chat) => (
            <ChatRow
              key={chat.id}
              chat={chat}
              current={chat.id === current}
              onOpen={() => go(chat.id)}
              onDeleted={() => chat.id === current && go(null)}
            />
          ))}
          {chats.data?.length === 0 && <p className="px-2.5 text-soft">No chats yet.</p>}
          {slow && <p className="px-2.5 text-soft">Waking up the server…</p>}
          {chats.isError && (
            <div className="px-2.5 text-soft">
              <p>{chats.error.message}</p>
              <button className="mt-1 text-accent underline" onClick={() => chats.refetch()}>
                Retry
              </button>
            </div>
          )}
        </nav>
      </aside>
    </>
  );
}

function useSlow(waiting: boolean): boolean {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!waiting) return setSlow(false);
    const timer = setTimeout(() => setSlow(true), SLOW_MS);
    return () => clearTimeout(timer);
  }, [waiting]);
  return slow;
}
