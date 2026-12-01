"use client";

import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";
import { keys } from "@/lib/query-client";
import { useChat } from "@/store/chat-store";

const ABOUT_ADS = [
  "Which five ads had the best ROAS last month?",
  "Do video ads or image ads have the better CTR?",
  "Show spend and ROAS per campaign",
];
const ABOUT_FILES = [
  "What are the main rules in the file I uploaded?",
  "Do the hooks of our five ads with the highest CTR follow the file I uploaded?",
];

/** Something to start with. Questions about files appear once there is one to ask about. */
export function ExampleQuestions() {
  const id = useChat((s) => s.conversationId);
  const send = useChat((s) => s.send);
  const files = useQuery({
    queryKey: keys.uploads(id ?? ""),
    queryFn: () => api.listUploads(id!),
    enabled: id !== null,
  });
  const ready = id !== null && files.data?.some((file) => file.status === "ready");
  return (
    <div className="mt-5 flex flex-wrap justify-center gap-2 text-sm">
      {[...(ready ? ABOUT_FILES : []), ...ABOUT_ADS].map((question) => (
        <button
          key={question}
          onClick={() => send(question)}
          className="rounded-full border border-line px-3.5 py-1.5 text-soft hover:bg-hover hover:text-ink"
        >
          {question}
        </button>
      ))}
    </div>
  );
}
