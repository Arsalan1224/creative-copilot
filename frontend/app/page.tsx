"use client";

import { Menu } from "lucide-react";
import { useEffect, useState } from "react";

import { ChatView } from "@/components/chat-view";
import { ErrorBoundary } from "@/components/error-boundary";
import { FilesMenu } from "@/components/files-menu";
import { Sidebar } from "@/components/sidebar";
import { SourcePanel } from "@/components/source-panel";
import { ThemeToggle } from "@/components/theme-toggle";
import { useChat } from "@/store/chat-store";

export default function Home() {
  const [ready, setReady] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const open = useChat((s) => s.open);

  // The chat is in the address, so a refresh or the back button returns to it.
  useEffect(() => {
    const follow = () => open(new URLSearchParams(location.search).get("c"));
    follow();
    setReady(true);
    addEventListener("popstate", follow);
    return () => removeEventListener("popstate", follow);
  }, [open]);

  return (
    <div className="flex h-dvh overflow-hidden">
      <ErrorBoundary>
        <Sidebar open={menuOpen} onClose={() => setMenuOpen(false)} />
      </ErrorBoundary>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-16 shrink-0 items-center gap-2 border-b border-line px-4">
          <button
            className="rounded-lg p-2 text-soft hover:bg-hover lg:hidden"
            aria-label="Open the list of chats"
            onClick={() => setMenuOpen(true)}
          >
            <Menu size={20} />
          </button>
          <FilesMenu />
          <div className="ml-auto">
            <ThemeToggle />
          </div>
        </header>
        <div className="flex min-h-0 flex-1">
          <ErrorBoundary>{ready && <ChatView />}</ErrorBoundary>
          <ErrorBoundary onReset={() => useChat.getState().openSource(null)}>
            <SourcePanel />
          </ErrorBoundary>
        </div>
      </div>
    </div>
  );
}
