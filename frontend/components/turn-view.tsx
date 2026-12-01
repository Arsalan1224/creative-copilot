"use client";

import { Check, Copy, Database, FileText, Film, RotateCcw } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Answer } from "./answer";
import { MessageFiles } from "./attachments";
import { ReasoningPane } from "./reasoning-pane";
import { Sources } from "./sources";
import type { Citation, Step, Turn, UploadedDocument } from "@/lib/api";
import type { LiveTurn } from "@/lib/live-turn";
import { evidenceOf, usedIn } from "@/lib/evidence";
import { isVideo, plainAnswer, usage } from "@/lib/text";
import { useChat } from "@/store/chat-store";

type SavedProps = { turn: Turn; files: UploadedDocument[]; canRetry: boolean };

export function SavedTurnView({ turn, files, canRetry }: SavedProps) {
  const problem =
    turn.status === "error" ? turn.error : turn.status === "interrupted" ? "Interrupted." : null;
  return (
    <TurnFrame question={turn.question} files={files}>
      <ReasoningPane
        timeline={turn.timeline}
        working={turn.status === "running"}
        hasAnswer={turn.answer !== ""}
        thinkingMs={turn.thinking_ms}
      />
      {turn.status === "running" && <p className="text-soft">Still answering…</p>}
      <Used timeline={turn.timeline} citations={turn.citations} />
      <Answer text={turn.answer} citations={turn.citations} />
      {turn.answer && <Sources sources={evidenceOf(turn)} />}
      {problem && <Problem message={problem} question={canRetry ? turn.question : undefined} />}
      {turn.latency_ms !== null && (
        <div className="flex items-center gap-3 text-xs text-soft">
          {turn.answer && <CopyButton text={plainAnswer(turn.answer)} />}
          <span title="The cost on Google's paid plan. The free plan charges nothing.">
            {usage(turn)}
          </span>
        </div>
      )}
    </TurnFrame>
  );
}

/** Small stickers: the files and data this answer used, not everything in the chat. */
function Used(turn: { timeline: Step[]; citations: Citation[] }) {
  const { files, cited, adData } = usedIn(turn);
  if (files.length === 0 && !adData) return null;
  const pill =
    "flex max-w-full items-center gap-1.5 rounded-full bg-accent-soft px-2.5 py-1 text-xs text-accent";
  return (
    <ul className="flex flex-wrap gap-2" aria-label="Used for this answer">
      {files.map((file) => (
        <li key={file} className={pill}>
          {isVideo(file) ? (
            <Film size={13} className="shrink-0" />
          ) : (
            <FileText size={13} className="shrink-0" />
          )}
          <span className="truncate">
            {cited ? "" : "Searched "}
            {file}
          </span>
        </li>
      ))}
      {adData && (
        <li className={pill}>
          <Database size={13} /> Ad data
        </li>
      )}
    </ul>
  );
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  return (
    <button className="flex items-center gap-1 hover:text-ink" onClick={copy}>
      {copied ? <Check size={13} /> : <Copy size={13} />} {copied ? "Copied" : "Copy"}
    </button>
  );
}

export function LiveTurnView({ turn, files }: { turn: LiveTurn; files: UploadedDocument[] }) {
  return (
    <TurnFrame question={turn.question} files={files}>
      <ReasoningPane
        timeline={turn.timeline}
        working={turn.state === "running" && !turn.answer}
        hasAnswer={turn.answer !== ""}
        thinkingMs={turn.thinkingMs}
        startedAt={turn.startedAt}
      />
      <Used timeline={turn.timeline} citations={[]} />
      <Answer text={turn.answer} citations={[]} />
      {turn.state === "stopping" && <p className="text-sm text-soft">Stopping…</p>}
      {turn.error && <Problem message={turn.error} question={turn.question} />}
    </TurnFrame>
  );
}

type FrameProps = { question: string; files: UploadedDocument[]; children: ReactNode };

function TurnFrame({ question, files, children }: FrameProps) {
  return (
    <article className="flex flex-col gap-4">
      <MessageFiles files={files} />
      <p className="ml-auto max-w-[85%] rounded-2xl bg-hover px-4 py-2.5 break-words whitespace-pre-wrap">
        {question}
      </p>
      {children}
    </article>
  );
}

/** With a question, it can be asked again. */
function Problem({ message, question }: { message: string; question?: string }) {
  const send = useChat((s) => s.send);
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center gap-3 rounded-xl bg-bad-soft px-4 py-2.5 text-sm text-bad"
    >
      <span>{message}</span>
      {question && (
        <button
          onClick={() => send(question)}
          className="flex items-center gap-1.5 font-medium underline"
        >
          <RotateCcw size={14} /> Retry
        </button>
      )}
    </div>
  );
}
