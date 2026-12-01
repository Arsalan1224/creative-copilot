"use client";

import { Database, ShieldCheck, TriangleAlert } from "lucide-react";
import { useState, type ReactNode } from "react";

import { launchDates, type Evidence } from "@/lib/evidence";
import { useChat } from "@/store/chat-store";

const FIRST = 5;

/** The references of an answer, right after it. Each opens the original on the right. */
export function Sources({ sources }: { sources: Evidence[] }) {
  const [all, setAll] = useState(false);
  if (sources.length === 0) return null;
  return (
    <section aria-label="Sources" className="border-t border-line pt-3 text-sm">
      <h3 className="mb-1 font-semibold">Sources</h3>
      <ol>
        {(all ? sources : sources.slice(0, FIRST)).map((source, index) => (
          <Reference key={index} source={source} />
        ))}
      </ol>
      {sources.length > FIRST && (
        <button className="mt-1 px-2 text-accent hover:underline" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${sources.length}`}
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
          <ShieldCheck
            size={14}
            className="inline text-good"
            aria-label="These exact words are in the file"
          />
        ) : (
          <TriangleAlert
            size={14}
            className="inline text-warn"
            aria-label="No exact quote: the whole passage"
          />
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

function Badge({ children }: { children: ReactNode }) {
  return (
    <span className="grid h-5 min-w-5 shrink-0 place-items-center rounded-md bg-accent-soft px-1 text-xs font-semibold text-accent">
      {children}
    </span>
  );
}

function isSame(a: Evidence, b: Evidence | null): boolean {
  if (a.kind === "document") return b?.kind === "document" && a.citation === b.citation;
  return b?.kind === "data" && a.step === b.step;
}
