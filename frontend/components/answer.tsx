"use client";

import * as Tooltip from "@radix-ui/react-tooltip";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

import type { Citation } from "@/lib/api";
import { linkCitations } from "@/lib/text";
import { useChat } from "@/store/chat-store";

const PLUGINS = [remarkGfm];

/** While the answer is being written, its citations are numbers without details. */
export function Answer({ text, citations }: { text: string; citations: Citation[] }) {
  if (!text) return null;
  return (
    <div className="markdown leading-relaxed break-words">
      <Markdown
        remarkPlugins={PLUGINS}
        components={{
          a: ({ href, children }) =>
            href?.startsWith("#S") ? (
              <Chip id={href.slice(1)} citation={citations.find((c) => `#${c.id}` === href)} />
            ) : (
              <a href={href} target="_blank" rel="noreferrer">
                {children}
              </a>
            ),
        }}
      >
        {linkCitations(text)}
      </Markdown>
    </div>
  );
}

const CHIP =
  "mx-0.5 inline-flex h-[1.35em] min-w-[1.35em] items-center justify-center rounded-md bg-accent-soft px-1 align-[0.1em] text-[0.72em] font-semibold text-accent";

function Chip({ id, citation }: { id: string; citation?: Citation }) {
  const openSource = useChat((s) => s.openSource);
  const number = id.slice(1);
  if (!citation) return <span className={CHIP}>{number}</span>;
  return (
    <Tooltip.Root>
      <Tooltip.Trigger asChild>
        <button
          className={`${CHIP} hover:bg-accent hover:text-page`}
          aria-label={`Source ${number}: ${citation.filename}, ${citation.location}`}
          onClick={() => openSource({ kind: "document", citation })}
        >
          {number}
        </button>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content
          sideOffset={6}
          collisionPadding={12}
          className="z-50 max-w-sm rounded-xl border border-line bg-page p-3 text-sm shadow-lg"
        >
          <p className="font-medium">
            {citation.filename}, {citation.location}
          </p>
          <p className="mt-1 line-clamp-4 text-soft">{citation.quotes[0] ?? citation.snippet}</p>
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}
