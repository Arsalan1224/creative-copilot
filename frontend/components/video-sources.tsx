"use client";

import * as Tooltip from "@radix-ui/react-tooltip";
import { Eye, Film, Info, MessageCircle, Type } from "lucide-react";
import { useState } from "react";

import { Badge } from "./badge";
import type { Citation } from "@/lib/api";
import { isSame, momentOf, type Moment, type VideoGroup } from "@/lib/evidence";
import { useChat } from "@/store/chat-store";

const FIRST = 6;
const ICONS = {
  spoken: { Icon: MessageCircle, label: "Spoken" },
  shown: { Icon: Type, label: "Text on screen" },
  seen: { Icon: Eye, label: "Seen" },
};

type Item = { citation: Citation; moment: Moment };

/** One card for each video: where its moments are, and a line for each. The words are an AI's,
 *  which is said once and not in every line. */
export function VideoSources({ filename, citations }: VideoGroup) {
  const [all, setAll] = useState(false);
  const items = citations.map((citation) => ({ citation, moment: momentOf(citation) }));
  return (
    <div className="mb-2 overflow-hidden rounded-xl border border-line">
      <div className="flex items-center gap-2 border-b border-line bg-panel px-3 py-2">
        <Film size={15} className="shrink-0 text-accent" />
        <span className="truncate font-medium" title={filename}>
          {filename}
        </span>
        <AboutNotes />
      </div>
      <TimeBar items={items} />
      <ol className="p-1">
        {(all ? items : items.slice(0, FIRST)).map((item) => (
          <MomentRow key={item.citation.id} {...item} />
        ))}
      </ol>
      {items.length > FIRST && (
        <button className="mb-2 ml-3 text-accent hover:underline" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${items.length}`}
        </button>
      )}
    </div>
  );
}

function MomentRow({ citation, moment }: Item) {
  const open = useChat((s) => s.openSource);
  const shown = useChat((s) => s.source);
  const source = { kind: "document" as const, citation };
  const kind = moment.heard && ICONS[moment.heard];
  return (
    <li>
      <button
        onClick={() => open(source)}
        title={moment.text}
        aria-current={isSame(source, shown) || undefined}
        className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1 text-left hover:bg-hover aria-[current]:bg-hover"
      >
        <Badge>{citation.id.slice(1)}</Badge>
        <span className="w-24 shrink-0 text-xs text-soft tabular-nums">{moment.time}</span>
        {kind && <kind.Icon size={13} className="shrink-0 text-soft" aria-label={kind.label} />}
        <span className="truncate">{moment.text}</span>
      </button>
    </li>
  );
}

/** The cited moments on the length of the video. The rows do the same for the keyboard. Without
 *  a passage about the whole video its length is not known. */
function TimeBar({ items }: { items: Item[] }) {
  const open = useChat((s) => s.openSource);
  const shown = useChat((s) => s.source);
  const length = items.find(({ moment }) => moment.whole)?.moment.end;
  const moments = items.filter(({ moment }) => !moment.whole);
  if (!length || moments.length === 0) return null;
  return (
    <div aria-hidden className="relative mx-3 mt-3 mb-1 h-2 rounded-full bg-line">
      {moments.map(({ citation, moment }) => {
        const source = { kind: "document" as const, citation };
        const active = isSame(source, shown);
        return (
          <button
            key={citation.id}
            tabIndex={-1}
            title={`${moment.time}  ${moment.text}`}
            onClick={() => open(source)}
            className={`absolute inset-y-0 rounded-full border-x border-page ${active ? "bg-accent" : "bg-accent/40 hover:bg-accent/70"}`}
            style={{
              left: `${(100 * moment.start) / length}%`,
              width: `${Math.max(2, (100 * (moment.end - moment.start)) / length)}%`,
            }}
          />
        );
      })}
    </div>
  );
}

function AboutNotes() {
  return (
    <Tooltip.Root>
      <Tooltip.Trigger asChild>
        <button className="ml-auto flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-soft hover:bg-hover">
          AI notes <Info size={13} />
        </button>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content
          sideOffset={6}
          collisionPadding={12}
          className="z-50 max-w-xs rounded-xl border border-line bg-page p-3 text-sm shadow-lg"
        >
          An AI watched the video and wrote these notes, so words may not be exact. Click a moment to
          play it and check.
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}
