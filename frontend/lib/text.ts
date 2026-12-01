/** [S3] becomes a link that the answer renders as a chip. */
export function linkCitations(answer: string): string {
  return answer.replace(/\[S(\d+)\](?!\()/g, "[$1](#S$1)");
}

/** The answer without its citation numbers, for copying. */
export function plainAnswer(answer: string): string {
  return answer.replace(/ ?\[S\d+\]/g, "");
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

export function seconds(ms: number): string {
  return `${Math.max(1, Math.round(ms / 1000))}s`;
}

export const MAX_UPLOAD_MB = Number(process.env.NEXT_PUBLIC_MAX_UPLOAD_MB ?? 10);
export const ACCEPTED = [".pdf", ".txt", ".md"];

/** Why a file can't be uploaded, or null. The server checks the content as well. */
export function fileProblem(file: { name: string; size: number }): string | null {
  const name = file.name.toLowerCase();
  if (!ACCEPTED.some((extension) => name.endsWith(extension)))
    return "Only PDF, TXT and MD files are supported.";
  if (file.size === 0) return "This file is empty.";
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024)
    return `This file is larger than ${MAX_UPLOAD_MB} MB.`;
  return null;
}
