"use client";

import {
  Brain,
  Check,
  ChevronRight,
  CircleAlert,
  CircleSlash,
  Database,
  FileSearch,
  LoaderCircle,
} from "lucide-react";
import { useEffect, useState } from "react";
import Markdown from "react-markdown";

import type { Step, ToolStep } from "@/lib/api";
import { paneTitle, stepDetails } from "@/lib/text";

type Props = {
  timeline: Step[];
  working: boolean;
  hasAnswer: boolean;
  thinkingMs: number | null;
  startedAt?: number; // while live
};

/** Folded once the answer starts; the reader can always toggle it. */
export function ReasoningPane({ timeline, working, hasAnswer, thinkingMs, startedAt }: Props) {
  const [choice, setChoice] = useState<boolean | null>(null);
  const open = choice ?? !hasAnswer;
  const steps = timeline.filter((step) => step.type === "tool").length;
  if (!working && timeline.length === 0) return null;

  return (
    <section className="rounded-xl border border-line text-sm">
      <button
        aria-expanded={open}
        onClick={() => setChoice(!open)}
        className="flex w-full items-center gap-2 px-3.5 py-2.5 text-left text-soft hover:text-ink"
      >
        {working ? (
          <LoaderCircle size={16} className="animate-spin text-accent" />
        ) : (
          <Brain size={16} />
        )}
        <span className="font-medium">
          {paneTitle(timeline, working, thinkingMs)}
        </span>
        {working && startedAt && <Timer since={startedAt} />}
        {!working && steps > 0 && (
          <span>
            · {steps} {steps === 1 ? "step" : "steps"}
          </span>
        )}
        <ChevronRight
          size={16}
          className={`ml-auto transition-transform ${open ? "rotate-90" : ""}`}
        />
      </button>
      {open && timeline.length > 0 && (
        <ol className="flex flex-col gap-3 border-t border-line px-3.5 py-3">
          {timeline.map((step, index) =>
            step.type === "thinking" ? (
              <li key={index} className="markdown text-soft">
                <Markdown>{step.text}</Markdown>
              </li>
            ) : (
              <ToolRow key={step.id} step={step} />
            ),
          )}
        </ol>
      )}
    </section>
  );
}

/** A click shows what the step was given and how long it took. */
function ToolRow({ step }: { step: ToolStep }) {
  const [open, setOpen] = useState(false);
  const Icon = step.name.includes("document") ? FileSearch : Database;
  const details = stepDetails(step);
  return (
    <li>
      <button
        aria-expanded={open}
        disabled={details.length === 0}
        onClick={() => setOpen(!open)}
        className="flex w-full items-start gap-2.5 text-left enabled:hover:text-accent"
      >
        <Icon size={16} className="mt-0.5 shrink-0 text-accent" />
        <span className="min-w-0 break-words">
          {step.label}
          {step.summary && <span className="text-soft"> · {step.summary}</span>}
        </span>
        <span className="mt-0.5 ml-auto shrink-0">
          <Status status={step.status} />
        </span>
      </button>
      {open && (
        <ul className="mt-1.5 ml-6.5 flex flex-col gap-0.5 text-xs break-words text-soft">
          <li>{step.name}</li>
          {details.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      )}
    </li>
  );
}

function Status({ status }: { status: ToolStep["status"] }) {
  switch (status) {
    case "running":
      return <LoaderCircle size={15} className="animate-spin text-soft" aria-label="Running" />;
    case "done":
      return <Check size={15} className="text-good" aria-label="Done" />;
    case "failed":
      return <CircleAlert size={15} className="text-bad" aria-label="Failed" />;
    case "stopped":
      return <CircleSlash size={15} className="text-soft" aria-label="Stopped" />;
  }
}

function Timer({ since }: { since: number }) {
  const [now, setNow] = useState(since);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(timer);
  }, []);
  return <span className="tabular-nums">{Math.floor((now - since) / 1000)}s</span>;
}
