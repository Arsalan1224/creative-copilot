"use client";

import { Database, ShieldCheck } from "lucide-react";
import { useState } from "react";

import { Badge } from "./badge";
import { VideoSources } from "./video-sources";
import { groupVideos, isSame, launchDates, type Evidence } from "@/lib/evidence";
import { useChat } from "@/store/chat-store";

const FIRST = 5;

/** The references of an answer, right after it. Each opens the original on the right. */
export function Sources({ sources }: { sources: Evidence[] }) {
  const [all, setAll] = useState(false);
  if (sources.length === 0) return null;
  const { videos, others } = groupVideos(sources);
  return (
    <section aria-label="Sources" className="border-t border-line pt-3 text-sm">
      <h3 className="mb-1 font-semibold">Sources</h3>
      {videos.map((video) => (
        <VideoSources key={video.citations[0].document_id} {...video} />
      ))}
      <ol>
        {(all ? others : others.slice(0, FIRST)).map((source, index) => (
          <Reference key={index} source={source} />
        ))}
      </ol>
      {others.length > FIRST && (
        <button className="mt-1 px-2 text-accent hover:underline" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${others.length}`}
        </button>
      )}
    </section>
  );
}

function Reference({ source }: { source: Evidence }) {
  const open = useChat((s) => s.openSource);
  const shown = useChat((s) => s.source);
  return (
    <li>
      <button
        onClick={() => open(source)}
        aria-current={isSame(source, shown) || undefined}
        className="flex w-full items-start gap-2.5 rounded-lg px-2 py-1.5 text-left hover:bg-hover aria-[current]:bg-hover"
      >
        {source.kind === "document" ? <FromFile {...source} /> : <FromData {...source} />}
      </button>
    </li>
  );
}

function FromFile({ citation }: Extract<Evidence, { kind: "document" }>) {
  const [quote] = citation.quotes;
  return (
    <>
      <Badge>{citation.id.slice(1)}</Badge>
      <span className="min-w-0 break-words">
        {quote ? `“${quote}”` : `${citation.snippet}…`}{" "}
        <span className="text-soft">
          {citation.filename}, {citation.location}
        </span>{" "}
        {quote ? (
          <span title="Checked: these exact words are in the file">
            <ShieldCheck
              size={14}
              className="inline text-good"
              aria-label="These exact words are in the file"
            />
          </span>
        ) : (
          <span className="text-soft">· whole passage</span>
        )}
      </span>
    </>
  );
}

function FromData({ step }: Extract<Evidence, { kind: "data" }>) {
  const { ads, groups } = step.data;
  const names =
    ads?.map((ad) => ad.ad_id) ??
    groups?.map(({ group }) => (group === "all" ? "All matching ads" : group)) ??
    [];
  const dates = launchDates(step.data);
  return (
    <>
      <Badge>
        <Database size={12} />
      </Badge>
      <span className="min-w-0 break-words">
        Ad data: {names.join(", ")}{" "}
        <span className="text-soft">
          {step.label}
          {dates && ` · ${dates}`}
        </span>
      </span>
    </>
  );
}
