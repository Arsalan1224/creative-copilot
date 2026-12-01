import type { Step, ToolStep, Turn } from "./api";

/** The model sometimes puts a citation in code marks, where Markdown would show it as it is. */
function withoutCodeMarks(answer: string): string {
  return answer.replace(/`([^`\n]*)`/g, (code, text) => (/\[S\d+\]/.test(text) ? text : code));
}

/** [S3] becomes a link that the answer renders as a chip. */
export function linkCitations(answer: string): string {
  return withoutCodeMarks(answer).replace(/\[S(\d+)\](?!\()/g, "[$1](#S$1)");
}

/** The answer without its citation numbers, for copying. */
export function plainAnswer(answer: string): string {
  return withoutCodeMarks(answer).replace(/ ?\[S\d+\]/g, "");
}

/** Cuts a text into parts, marking every quote. Without quotes, all of it is marked. */
export function highlight(text: string, quotes: string[]): { text: string; marked: boolean }[] {
  const ranges = quotes
    .map((quote) => ({ start: text.indexOf(quote), length: quote.length }))
    .filter(({ start, length }) => start >= 0 && length > 0)
    .map(({ start, length }) => ({ start, end: start + length }))
    .sort((a, b) => a.start - b.start);
  if (ranges.length === 0) return [{ text, marked: true }];

  const parts: { text: string; marked: boolean }[] = [];
  let position = 0;
  for (const { start, end } of ranges) {
    if (end <= position) continue;
    const from = Math.max(start, position);
    if (from > position) parts.push({ text: text.slice(position, from), marked: false });
    parts.push({ text: text.slice(from, end), marked: true });
    position = end;
  }
  if (position < text.length) parts.push({ text: text.slice(position), marked: false });
  return parts;
}

/** What the pane is called: "Thought" only if the model sent its thoughts. */
export function paneTitle(timeline: Step[], working: boolean, thinkingMs: number | null): string {
  const thought = timeline.some((step) => step.type === "thinking");
  if (working) return thought ? "Thinking…" : "Working…";
  if (thinkingMs === null) return "Stopped";
  return `${thought ? "Thought" : "Worked"} for ${seconds(thinkingMs)}`;
}

/** The inputs of a step and how long it took, one line each. */
export function stepDetails(step: ToolStep): string[] {
  const lines = Object.entries(step.args ?? {})
    .filter(([, value]) => value !== null && value !== "" && String(value) !== "")
    .map(([name, value]) => {
      const text = Array.isArray(value) ? value.join(", ") : String(value);
      return `${name.replaceAll("_", " ")}: ${text}`;
    });
  if (step.duration_ms !== undefined) lines.push(`took ${(step.duration_ms / 1000).toFixed(2)} s`);
  return lines;
}

/** Time, tokens and cost of an answer. */
export function usage(turn: Pick<Turn, "latency_ms" | "input_tokens" | "output_tokens" | "cost">) {
  const tokens = (turn.input_tokens ?? 0) + (turn.output_tokens ?? 0);
  return [
    turn.latency_ms !== null && seconds(turn.latency_ms),
    tokens > 0 && `${tokens.toLocaleString("en")} tokens`,
    turn.cost !== null && turn.cost > 0 && `$${turn.cost.toFixed(4)}`,
  ]
    .filter(Boolean)
    .join(" · ");
}

export function seconds(ms: number): string {
  return `${Math.max(1, Math.round(ms / 1000))}s`;
}

export const MAX_UPLOAD_MB = Number(process.env.NEXT_PUBLIC_MAX_UPLOAD_MB ?? 10);
// A host that limits uploads limits videos too, so that limit counts if this one is not set.
export const MAX_VIDEO_MB = Number(
  process.env.NEXT_PUBLIC_MAX_VIDEO_MB ?? process.env.NEXT_PUBLIC_MAX_UPLOAD_MB ?? 50,
);
const VIDEOS = [".mp4", ".mov"];
export const ACCEPTED = [".pdf", ".txt", ".md", ...VIDEOS];

/** The server keeps the ending of a name, so it tells what kind of file it is. */
export function isVideo(name: string): boolean {
  return VIDEOS.some((extension) => name.toLowerCase().endsWith(extension));
}

/** Why a file can't be uploaded, or null. The server checks the content as well. */
export function fileProblem(file: { name: string; size: number }): string | null {
  const name = file.name.toLowerCase();
  if (!ACCEPTED.some((extension) => name.endsWith(extension)))
    return "Only PDF, TXT, MD, MP4 and MOV files are supported.";
  if (file.size === 0) return "This file is empty.";
  const limit = isVideo(name) ? MAX_VIDEO_MB : MAX_UPLOAD_MB;
  if (file.size > limit * 1024 * 1024) return `This file is larger than ${limit} MB.`;
  return null;
}
