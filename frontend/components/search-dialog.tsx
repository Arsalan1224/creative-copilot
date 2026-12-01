"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { CornerDownLeft, MessageCircle, Search, X } from "lucide-react";
import { useEffect, useState, type KeyboardEvent, type ReactNode } from "react";

import { api } from "@/lib/api";
import { keys } from "@/lib/query-client";

const TYPING_MS = 250;
const RECENT = 8;

/** The button in the sidebar and the dialog it opens. */
export function SearchChats({ onOpen }: { onOpen: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger className="mt-1 flex w-full items-center gap-3 rounded-xl border border-transparent px-4 py-2.5 hover:bg-hover">
        <Search size={18} /> Search chats
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/50" />
        <Dialog.Content
          aria-describedby={undefined}
          className="fixed top-[10dvh] left-1/2 z-50 flex max-h-[min(36rem,80dvh)] w-[calc(100vw-2rem)] max-w-2xl -translate-x-1/2 flex-col overflow-hidden rounded-2xl border border-line bg-panel shadow-xl"
        >
          <Dialog.Title className="sr-only">Search chats</Dialog.Title>
          <SearchPanel
            onOpen={(id) => {
              setOpen(false);
              onOpen(id);
            }}
          />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function SearchPanel({ onOpen }: { onOpen: (id: string) => void }) {
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const words = useDelayed(text.trim());
  const searching = words !== "";
  const recent = useQuery({ queryKey: keys.conversations, queryFn: api.listConversations });
  const results = useQuery({
    queryKey: ["search", words],
    queryFn: () => api.searchConversations(words),
    enabled: searching,
    placeholderData: keepPreviousData,
    gcTime: 0, // a chat may be renamed or deleted before the next search
  });
  const list = searching ? results : recent;
  const chats = (list.data ?? []).slice(0, searching ? undefined : RECENT);
  // Until the list matches what was typed, Enter could open the wrong chat.
  const settled = words === text.trim() && !list.isPlaceholderData;

  useEffect(() => setActive(0), [words]);
  useEffect(() => {
    document.getElementById(optionId(active))?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing || chats.length === 0) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (step) {
      event.preventDefault();
      setActive((active + step + chats.length) % chats.length);
    }
    if (event.key === "Enter" && settled && !list.isError && chats[active])
      onOpen(chats[active].id);
  };

  return (
    <>
      <div className="flex items-center gap-3 border-b border-line px-5 py-3">
        <Search size={18} className="shrink-0 text-soft" />
        <input
          autoFocus
          role="combobox"
          aria-label="Search chats"
          aria-expanded={chats.length > 0}
          aria-controls="search-results"
          aria-activedescendant={chats[active] && optionId(active)}
          autoComplete="off"
          placeholder="Search titles and messages"
          maxLength={100}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={onKeyDown}
          className="min-w-0 flex-1 bg-transparent py-1 text-base outline-none placeholder:text-soft"
        />
        <Dialog.Close
          aria-label="Close the search"
          className="rounded-lg p-1.5 text-soft hover:bg-hover hover:text-ink"
        >
          <X size={18} />
        </Dialog.Close>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-2.5">
        <h2 className="px-2.5 py-2 text-xs font-medium text-soft">
          {searching ? "Results" : "Recent"}
        </h2>
        {list.isError ? (
          <div className="px-2.5 pb-3 text-sm text-soft">
            <p role="alert">{list.error.message}</p>
            <button className="mt-1 text-accent underline" onClick={() => list.refetch()}>
              Retry
            </button>
          </div>
        ) : (
          <ul id="search-results" role="listbox" aria-label="Chats">
            {chats.map((chat, index) => (
              <li
                key={chat.id}
                id={optionId(index)}
                role="option"
                aria-selected={index === active}
                onMouseMove={() => setActive(index)}
                onClick={() => onOpen(chat.id)}
                className="group flex cursor-pointer items-center gap-3 rounded-lg px-2.5 py-2 aria-selected:bg-hover"
              >
                <MessageCircle size={17} className="shrink-0 text-soft" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{chat.title}</span>
                  {chat.match && (
                    <span className="block truncate text-xs text-soft">{chat.match}</span>
                  )}
                </span>
                <CornerDownLeft
                  size={16}
                  className="invisible shrink-0 text-soft group-aria-selected:visible pointer-coarse:hidden"
                />
              </li>
            ))}
          </ul>
        )}
        <p role="status" className="px-2.5 text-sm break-words text-soft empty:hidden">
          {list.isPending && "Searching…"}
          {list.isSuccess &&
            chats.length === 0 &&
            (searching ? `Nothing found for “${words}”.` : "No chats yet.")}
        </p>
      </div>

      <footer className="flex gap-5 border-t border-line px-5 py-2.5 text-xs text-soft pointer-coarse:hidden">
        <span>
          Close <Key>Esc</Key>
        </span>
        <span>
          Move <Key>↑</Key> <Key>↓</Key>
        </span>
        <span>
          Open <Key>↵</Key>
        </span>
      </footer>
    </>
  );
}

const optionId = (index: number) => `search-result-${index}`;

function Key({ children }: { children: ReactNode }) {
  return <kbd className="ml-0.5 rounded border border-line px-1.5 py-0.5 font-sans">{children}</kbd>;
}

/** The value once it has not changed for a moment, so that not every letter is a request. */
function useDelayed(value: string): string {
  const [delayed, setDelayed] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDelayed(value), TYPING_MS);
    return () => clearTimeout(timer);
  }, [value]);
  return delayed;
}
