"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowDown } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { ExampleQuestions } from "./example-questions";
import { Logo } from "./logo";
import { MessageInput } from "./message-input";
import { useAttachments } from "./attachments";
import { LiveTurnView, SavedTurnView } from "./turn-view";
import { api } from "@/lib/api";
import { keys } from "@/lib/query-client";
import { useChat, useLiveTurn } from "@/store/chat-store";

const RUNNING_POLL_MS = 2000;

export function ChatView() {
  const id = useChat((s) => s.conversationId);
  const upload = useChat((s) => s.upload);
  const live = useLiveTurn();
  const [dragging, setDragging] = useState(false);

  const chat = useQuery({
    queryKey: keys.conversation(id ?? ""),
    queryFn: () => api.getConversation(id!),
    enabled: id !== null,
    // A turn that runs without us, for example after a refresh: wait for its end.
    refetchInterval: ({ state }) => {
      const last = state.data?.turns.at(-1);
      return last?.status === "running" && last.id !== live?.id ? RUNNING_POLL_MS : false;
    },
  });
  const turns = (id && chat.data?.turns.filter((turn) => turn.id !== live?.id)) || [];
  const runningElsewhere = turns.at(-1)?.status === "running";
  const busy = runningElsewhere || (live !== undefined && live.state !== "failed");
  const empty = turns.length === 0 && !live;

  const files = useAttachments(turns);

  const { list, away, jump } = useStickToBottom(id, [turns.length, live]);

  const input = (
    <>
      <MessageInput busy={busy} canStop={live?.state === "running"} turns={turns} />
      <p className="mt-2 text-center text-xs text-soft">
        Please don&apos;t upload private files. AI can make mistakes; check the sources.
      </p>
    </>
  );

  return (
    <main
      className="relative flex min-w-0 flex-1 flex-col"
      onDragOver={(event) => {
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragging(false);
      }}
      onDrop={(event) => {
        event.preventDefault();
        setDragging(false);
        upload([...event.dataTransfer.files]);
      }}
    >
      {id && chat.isPending ? (
        <p className="m-auto text-soft">Loading…</p>
      ) : id && chat.isError && !chat.data ? (
        <div className="m-auto p-6 text-center">
          <p>{chat.error.message}</p>
          <button className="mt-2 text-accent underline" onClick={() => chat.refetch()}>
            Retry
          </button>
        </div>
      ) : empty ? (
        <div className="m-auto w-full max-w-3xl p-4 text-center">
          <Logo size={68} />
          <h1 className="mt-6 text-4xl font-semibold tracking-tight">How can I help you?</h1>
          <p className="mt-3 mb-8 text-lg text-soft">
            Ask about your ads, or attach a brand guide, brief or video.
          </p>
          {input}
          <ExampleQuestions />
        </div>
      ) : (
        <>
          <div ref={list} className="min-h-0 flex-1 overflow-y-auto [scrollbar-gutter:stable]">
            <div className="mx-auto flex max-w-3xl flex-col gap-10 px-4 py-8">
              {turns.map((turn, index) => (
                <SavedTurnView
                  key={turn.id}
                  turn={turn}
                  files={files.of(turn.id)}
                  canRetry={index === turns.length - 1 && !live}
                />
              ))}
              {live && <LiveTurnView turn={live} files={files.byId(live.files)} />}
            </div>
          </div>
          {away && (
            <div className="relative">
              <button
                aria-label="Jump to the latest message"
                onClick={jump}
                className="absolute bottom-3 left-1/2 -translate-x-1/2 rounded-full border border-line bg-page p-2 shadow-md hover:bg-hover"
              >
                <ArrowDown size={18} />
              </button>
            </div>
          )}
          <div className="overflow-y-auto [scrollbar-gutter:stable]">
            <div className="mx-auto w-full max-w-3xl px-4 pb-3">
              {input}
            </div>
          </div>
        </>
      )}
      {dragging && (
        <div className="pointer-events-none absolute inset-3 grid place-items-center rounded-2xl border-2 border-dashed border-accent bg-accent-soft/90 text-lg font-medium">
          Drop files to add them to this chat
        </div>
      )}
    </main>
  );
}

/** Follows new text, unless the reader has scrolled up. */
function useStickToBottom(chat: string | null, changes: unknown[]) {
  const list = useRef<HTMLDivElement>(null);
  const [away, setAway] = useState(false);
  const jump = () => {
    if (list.current) list.current.scrollTop = list.current.scrollHeight;
  };
  useEffect(() => {
    const element = list.current;
    if (!element) return;
    const onScroll = () =>
      setAway(element.scrollHeight - element.scrollTop - element.clientHeight > 80);
    element.addEventListener("scroll", onScroll);
    return () => element.removeEventListener("scroll", onScroll);
  });
  useEffect(() => {
    if (!away) jump();
  }, changes);
  useEffect(() => {
    setAway(false);
    jump();
  }, [chat]);
  return { list, away, jump };
}
