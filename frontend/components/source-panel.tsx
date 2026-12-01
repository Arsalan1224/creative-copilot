"use client";

import { useQuery } from "@tanstack/react-query";
import { ExternalLink, Film, X } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { VideoPlayer } from "./video-player";
import { api, ApiError, type AdData, type Citation, type Metrics, type Source } from "@/lib/api";
import { calculations, launchDates, usedMetrics } from "@/lib/evidence";
import { openOriginal } from "@/lib/open-file";
import { keys } from "@/lib/query-client";
import { highlight, isVideo } from "@/lib/text";
import { useChat } from "@/store/chat-store";

/** The original behind a part of an answer. Always plain text, never HTML. */
export function SourcePanel() {
  const id = useChat((s) => s.conversationId);
  const source = useChat((s) => s.source);
  const close = useChat((s) => s.openSource);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && close(null);
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [close]);

  if (!id || !source) return null;
  return source.kind === "document" ? (
    <DocumentSource
      key={source.citation.chunk_id + source.citation.id}
      conversationId={id}
      citation={source.citation}
    />
  ) : (
    <DataSource
      key={source.step.id}
      label={source.step.label}
      data={source.step.data}
      answer={source.answer}
    />
  );
}

type PanelProps = { title: string; header: ReactNode; media?: ReactNode; children: ReactNode };

function Panel({ title, header, media, children }: PanelProps) {
  const close = useChat((s) => s.openSource);
  return (
    <aside
      aria-label="Source"
      className="fixed inset-0 z-40 flex flex-col bg-panel lg:static lg:z-auto lg:w-[31rem] lg:shrink-0 lg:border-l lg:border-line"
    >
      <header className="flex items-start gap-3 border-b border-line p-4">
        <div className="min-w-0 text-sm text-soft">
          <h2 className="truncate text-base font-semibold text-ink" title={title}>
            {title}
          </h2>
          {header}
        </div>
        <button
          autoFocus
          aria-label="Close the source"
          className="ml-auto rounded-lg p-1.5 text-soft hover:bg-hover"
          onClick={() => close(null)}
        >
          <X size={18} />
        </button>
      </header>
      {media && <div className="border-b border-line p-4">{media}</div>}
      <div className="min-h-0 flex-1 overflow-y-auto p-4 text-sm leading-relaxed break-words">
        {children}
      </div>
    </aside>
  );
}

/** Where the original should be opened: the page of a PDF, the second of a video. */
function placeIn({ media_type, location_start }: Source): string {
  if (media_type === "application/pdf") return `#page=${location_start}`;
  return media_type.startsWith("video/") ? `#t=${location_start}` : "";
}

function DocumentSource(props: { conversationId: string; citation: Citation }) {
  const { conversationId, citation } = props;
  const first = useRef<HTMLElement>(null);
  const source = useQuery({
    queryKey: keys.source(conversationId, citation.chunk_id),
    queryFn: () => api.getSource(conversationId, citation.chunk_id),
    staleTime: Infinity,
  });

  // Braces: new Chrome versions return a Promise here, and React would call it as a clean-up.
  useEffect(() => {
    first.current?.scrollIntoView({ block: "center" });
  }, [source.data]);

  const gone = source.error instanceof ApiError && source.error.status === 404;
  const place = source.data ? placeIn(source.data) : "";
  const video = isVideo(citation.filename);
  const [problem, setProblem] = useState<string | null>(null);
  const parts = source.data ? highlight(source.data.text, citation.quotes) : [];
  const firstMarked = parts.findIndex((part) => part.marked);

  return (
    <Panel
      title={citation.filename}
      header={
        <>
          <p>
            {citation.location}
            {citation.section && ` · ${citation.section}`}
          </p>
          {video && (
            <p className="mt-1">
              <Film size={14} className="inline align-[-0.15em]" /> AI description of the video. Words
              may not be exact: play the moment to check.
            </p>
          )}
          <button
            className="mt-1 inline-flex items-center gap-1 text-accent hover:underline"
            onClick={() => {
              setProblem(null);
              openOriginal(conversationId, citation.document_id, place).catch((error: Error) =>
                setProblem(error.message),
              );
            }}
          >
            Open original <ExternalLink size={13} />
          </button>
          {problem && (
            <p role="alert" className="text-bad">
              {problem}
            </p>
          )}
        </>
      }
      media={
        video &&
        source.data && (
          <VideoPlayer
            conversationId={conversationId}
            documentId={citation.document_id}
            start={source.data.location_start}
          />
        )
      }
    >
      {source.isPending && <p className="text-soft">Loading…</p>}
      {source.isError && (
        <p className="text-bad">
          {gone ? "The file of this source was removed from the chat." : source.error.message}{" "}
          {!gone && (
            <button className="underline" onClick={() => source.refetch()}>
              Retry
            </button>
          )}
        </p>
      )}
      {source.data && (
        <div className="whitespace-pre-wrap">
          {source.data.before && <p className="mb-3 text-soft">{source.data.before}</p>}
          <p>
            {parts.map((part, index) =>
              part.marked ? (
                <mark
                  key={index}
                  ref={index === firstMarked ? first : undefined}
                  className="rounded-sm bg-mark text-ink"
                >
                  {part.text}
                </mark>
              ) : (
                part.text
              ),
            )}
          </p>
          {source.data.after && <p className="mt-3 text-soft">{source.data.after}</p>}
        </div>
      )}
    </Panel>
  );
}

function DataSource({ label, data, answer }: { label: string; data: AdData; answer: string }) {
  const [all, setAll] = useState(false);
  const used = usedMetrics(data, answer);
  const rows = { show: all ? null : used, main: data.metric };
  return (
    <Panel
      title="Ad data"
      header={
        <>
          <p>{label}</p>
          <p>{[launchDates(data), "money in PKR"].filter(Boolean).join(" · ")}</p>
          <button className="mt-1 text-accent hover:underline" onClick={() => setAll(!all)}>
            {all ? "Show only what the answer used" : "Show all details"}
          </button>
        </>
      }
    >
      <ul className="flex flex-col gap-4">
        {data.ads?.map((ad) => (
          <li key={ad.ad_id}>
            <h3 className="font-semibold">
              {ad.ad_id} · {ad.ad_name}
            </h3>
            <p className="text-soft">
              {ad.campaign} · launched {ad.launched_on}
              {(all || answer.includes(`“${ad.cta}”`) || answer.includes(`"${ad.cta}"`)) &&
                ` · CTA “${ad.cta}”`}
            </p>
            {(all || answer.includes(ad.hook)) && <p>“{ad.hook}”</p>}
            <Calculations metrics={ad} {...rows} />
          </li>
        ))}
        {data.groups?.map((group) => (
          <li key={group.group}>
            <h3 className="font-semibold">
              {group.group === "all" ? "All matching ads" : group.group}
            </h3>
            <p className="text-soft">{group.ads} ads</p>
            <Calculations metrics={group} {...rows} />
          </li>
        ))}
      </ul>
    </Panel>
  );
}

type CalculationsProps = { metrics: Metrics; show: Set<string> | null; main?: string };

function Calculations({ metrics, show, main }: CalculationsProps) {
  const lines = calculations(metrics).filter((line) => !show || show.has(line.key));
  return (
    <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 rounded-lg border border-line p-2.5">
      {lines.map((line) => (
        <div
          key={line.key}
          className={`col-span-2 grid grid-cols-subgrid ${line.key === main ? "font-semibold text-accent" : ""}`}
        >
          <dt>
            {line.name} {line.value}
          </dt>
          <dd className="text-right text-xs leading-6 font-normal text-soft">{line.formula}</dd>
        </div>
      ))}
    </dl>
  );
}
