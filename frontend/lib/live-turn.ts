import type { Step, ToolStep } from "./api";

/** A turn while it is being answered, or one that failed before it was saved. */
export type LiveTurn = {
  id?: string; // known once the server has accepted the question
  question: string;
  files: string[]; // ids of the files that were sent with it
  timeline: Step[];
  answer: string;
  startedAt: number;
  thinkingMs: number | null;
  state: "running" | "stopping" | "failed";
  error: string | null;
};

export function newLiveTurn(question: string, now: number, files: string[] = []): LiveTurn {
  return {
    question,
    files,
    timeline: [],
    answer: "",
    startedAt: now,
    thinkingMs: null,
    state: "running",
    error: null,
  };
}

/** The turn after one event of the stream. `done` is handled by the store. */
export function applyEvent(turn: LiveTurn, event: string, data: any, now: number): LiveTurn {
  switch (event) {
    case "start":
      return { ...turn, id: data.id };
    case "thinking": {
      const last = turn.timeline.at(-1);
      if (last?.type !== "thinking")
        return { ...turn, timeline: [...turn.timeline, { type: "thinking", text: data.text }] };
      const longer = { ...last, text: last.text + data.text };
      return { ...turn, timeline: [...turn.timeline.slice(0, -1), longer] };
    }
    case "tool_start": {
      const step: ToolStep = {
        type: "tool",
        id: data.id,
        name: data.name,
        label: data.label,
        args: data.args,
        status: "running",
        summary: null,
      };
      return { ...turn, timeline: [...turn.timeline, step] };
    }
    case "tool_end": {
      const timeline = turn.timeline.map((step) =>
        step.type === "tool" && step.id === data.id
          ? {
              ...step,
              status: data.status,
              summary: data.summary,
              files: data.files,
              duration_ms: data.duration_ms,
            }
          : step,
      );
      return { ...turn, timeline };
    }
    case "token":
      return {
        ...turn,
        answer: turn.answer + data.text,
        thinkingMs: turn.thinkingMs ?? now - turn.startedAt,
      };
    case "reset": // the text so far was not the answer
      return { ...turn, answer: "", thinkingMs: null };
    case "error":
      return fail(turn, data.message);
    default:
      return turn;
  }
}

/** Keeps what arrived so far. */
export function fail(turn: LiveTurn, message: string): LiveTurn {
  const timeline = turn.timeline.map((step) =>
    step.type === "tool" && step.status === "running"
      ? { ...step, status: "stopped" as const }
      : step,
  );
  return { ...turn, timeline, state: "failed", error: message };
}
