import { describe, expect, it } from "vitest";

import { applyEvent, fail, newLiveTurn, type LiveTurn } from "../lib/live-turn";
import {
  calculations,
  evidenceOf,
  groupVideos,
  momentOf,
  usedIn,
  usedMetrics,
} from "../lib/evidence";
import { splitFiles } from "../lib/attachments";
import { describeFile, describePending } from "../lib/files";
import {
  fileProblem,
  isVideo,
  highlight,
  linkCitations,
  paneTitle,
  plainAnswer,
  seconds,
  stepDetails,
  usage,
} from "../lib/text";

const play = (...events: [string, any][]): LiveTurn =>
  events.reduce(
    (turn, [event, data], index) => applyEvent(turn, event, data, (index + 1) * 1000),
    newLiveTurn("Q", 0),
  );
const tool = { id: "t1", name: "rank_ads", label: "Ranking ads" };

describe("the pane above an answer", () => {
  const thought = [{ type: "thinking" as const, text: "Hm" }];
  const step = { ...tool, type: "tool" as const, status: "done" as const, summary: "5 ads" };

  it("says thought only if the model sent thoughts", () => {
    expect(paneTitle(thought, false, 2000)).toBe("Thought for 2s");
    expect(paneTitle([step], false, 2000)).toBe("Worked for 2s");
    expect(paneTitle(thought, true, null)).toBe("Thinking…");
    expect(paneTitle([step], true, null)).toBe("Working…");
    expect(paneTitle([step], false, null)).toBe("Stopped");
  });

  it("shows what a step was given, without empty inputs", () => {
    const args = { metric: "ctr", limit: 5, campaign: null, ad_ids: ["AD-1", "AD-2"], date_from: "" };
    expect(stepDetails({ ...step, args, duration_ms: 1234 })).toEqual([
      "metric: ctr",
      "limit: 5",
      "ad ids: AD-1, AD-2",
      "took 1.23 s",
    ]);
    expect(stepDetails(step)).toEqual([]);
    expect(stepDetails({ ...step, args: { ad_ids: [] } })).toEqual([]);
  });

  it("shows time, tokens and cost, as far as they are known", () => {
    const turn = { latency_ms: 4200, input_tokens: 6882, output_tokens: 161, cost: 0.002467 };
    expect(usage(turn)).toBe("4s · 7,043 tokens · $0.0025");
    expect(usage({ ...turn, cost: null })).toBe("4s · 7,043 tokens");
    expect(usage({ latency_ms: 900, input_tokens: null, output_tokens: null, cost: null })).toBe("1s");
  });
});

describe("a live turn", () => {
  it("joins thinking texts until a tool starts", () => {
    const turn = play(
      ["start", { id: "1" }],
      ["thinking", { text: "a" }],
      ["thinking", { text: "b" }],
      ["tool_start", tool],
      ["thinking", { text: "c" }],
    );
    expect(turn.id).toBe("1");
    expect(turn.timeline.map((s) => (s.type === "thinking" ? s.text : s.label))).toEqual([
      "ab",
      "Ranking ads",
      "c",
    ]);
  });

  it("finishes the right tool", () => {
    const turn = play(
      ["tool_start", tool],
      ["tool_start", { ...tool, id: "t2" }],
      ["tool_end", { id: "t2", status: "done", summary: "5 ads" }],
    );
    expect(turn.timeline).toMatchObject([
      { id: "t1", status: "running" },
      { id: "t2", status: "done", summary: "5 ads" },
    ]);
  });

  it("stops the thinking clock at the first token", () => {
    const turn = play(["thinking", { text: "a" }], ["token", { text: "x" }], ["token", { text: "y" }]);
    expect([turn.answer, turn.thinkingMs]).toEqual(["xy", 2000]);
  });

  it("takes back text that was not the answer", () => {
    const turn = play(["token", { text: "Let me look" }], ["reset", {}]);
    expect([turn.answer, turn.thinkingMs]).toEqual(["", null]);
  });

  it("keeps what arrived when it fails", () => {
    const turn = play(["tool_start", tool], ["token", { text: "so far" }], ["error", { message: "Busy" }]);
    expect(turn).toMatchObject({ answer: "so far", state: "failed", error: "Busy" });
    expect(turn.timeline[0]).toMatchObject({ status: "stopped" });
    expect(fail(turn, "Lost").error).toBe("Lost");
  });
});

it("turns citations into links, and leaves other brackets alone", () => {
  expect(linkCitations("A [S1][S12] [x](http://y) [Sale] [S1](z)")).toBe(
    "A [1](#S1)[12](#S12) [x](http://y) [Sale] [S1](z)",
  );
});

it("takes citations out of code marks, and leaves other code alone", () => {
  expect(linkCitations("Rule: `[S3]` and `[S4][S5]`, but `Shop now` stays")).toBe(
    "Rule: [3](#S3) and [4](#S4)[5](#S5), but `Shop now` stays",
  );
  expect(linkCitations("`Shop now` [S1] or `Explore`")).toBe("`Shop now` [1](#S1) or `Explore`");
  expect(plainAnswer("Rule `[S3]`. Use `Shop now`.")).toBe("Rule. Use `Shop now`.");
});

describe("highlighting", () => {
  const marked = (text: string, quotes: string[]) =>
    highlight(text, quotes)
      .map((part) => (part.marked ? `<${part.text}>` : part.text))
      .join("");

  it.each([
    ["one two three", ["two"], "one <two> three"],
    ["one two three", ["three", "one"], "<one> two <three>"],
    ["one two three", ["one two", "two three"], "<one two>< three>"],
    ["one two three", ["one two three", "two"], "<one two three>"],
    ["one two", [], "<one two>"],
    ["one two", ["missing"], "<one two>"],
    ["<b>one</b>", ["one"], "<b><one></b>"],
  ])("%s with %j", (text, quotes, expected) => {
    expect(marked(text, quotes)).toBe(expected);
  });
});

it.each([
  ["guide.PDF", 10, null],
  ["photo.png", 10, "Only PDF, TXT, MD, MP4 and MOV files are supported."],
  ["ad.MP4", 11 * 1024 * 1024, null],
  ["ad.mov", 51 * 1024 * 1024, "This file is larger than 50 MB."],
  ["a.txt", 0, "This file is empty."],
  ["a.txt", 11 * 1024 * 1024, "This file is larger than 10 MB."],
])("checks %s of %i bytes", (name, size, problem) => {
  expect(fileProblem({ name, size })).toBe(problem);
});

it("knows a video by the end of its name", () => {
  expect(["ad.mp4", "AD (2).MOV", "mp4.pdf", "guide.txt"].map(isVideo)).toEqual([
    true,
    true,
    false,
    false,
  ]);
});

describe("the moments of a video", () => {
  const cite = (values: object) =>
    ({ location: "00:10–00:16", section: "Timeline", snippet: "", quotes: [], ...values }) as any;
  const snippet = "Spoken: Each quilt takes 14 hours to stitch.\nOn screen: 14 hours\nSeen: A bed.";

  it.each([
    [[], "spoken", "Each quilt takes 14 hours to stitch."],
    [["14 hours of"], null, "14 hours of"],
    [["On screen: 14 hours"], "shown", "14 hours"],
    [["A bed."], "seen", "A bed."],
    [["Spoken: Each quilt takes 14 hours to stitch.\nOn screen: 14 hours"], "spoken", "Each quilt takes 14 hours to stitch."],
  ])("with the quotes %j", (quotes, heard, text) => {
    expect(momentOf(cite({ snippet, quotes }))).toMatchObject({ heard, text, start: 10, end: 16 });
  });

  it("knows the whole video and a single second", () => {
    const summary = cite({ section: "Summary", location: "00:00–01:05", snippet: "An ad." });
    expect(momentOf(summary)).toMatchObject({ time: "Whole video", text: "An ad.", end: 65, heard: null });
    expect(momentOf(cite({ location: "00:07" }))).toMatchObject({ start: 7, end: 7 });
  });

  it("are put together, apart from other sources", () => {
    const of = (filename: string, document_id: string, id: string) => ({
      kind: "document" as const,
      citation: cite({ filename, document_id, id }),
    });
    const a = of("ad.mp4", "1", "S1"), b = of("guide.pdf", "2", "S2"), c = of("ad.mp4", "1", "S3");
    const { videos, others } = groupVideos([a, b, c, of("two.mov", "3", "S4")]);
    expect(videos.map((v) => [v.filename, v.citations.map((x) => x.id)])).toEqual([
      ["ad.mp4", ["S1", "S3"]],
      ["two.mov", ["S4"]],
    ]);
    expect(others).toEqual([b]);
  });
});

describe("files and the message they were sent with", () => {
  const file = (id: string, at: string) => ({ id, created_at: `2026-12-01T10:${at}Z` }) as any;
  const turn = (id: string, at: string) => ({ id, created_at: `2026-12-01T10:${at}Z` }) as any;
  // The API lists the newest first.
  const files = [file("d", "09:00"), file("c", "05:00"), file("b", "01:30"), file("a", "01:00")];
  const turns = [turn("1", "02:00"), turn("2", "04:00"), turn("3", "06:00")];

  it("belong to the next message, in the order they were added", () => {
    const { sent, unsent } = splitFiles(files, turns);
    const ids = (id: string) => sent.get(id)?.map((f) => f.id);
    expect([ids("1"), ids("2"), ids("3")]).toEqual([["a", "b"], undefined, ["c"]]);
    expect(unsent.map((f) => f.id)).toEqual(["d"]);
  });

  it("are all unsent before the first message", () => {
    expect(splitFiles(files, []).unsent.map((f) => f.id)).toEqual(["a", "b", "c", "d"]);
  });
});

it("says that a video is being watched", () => {
  const file = { status: "processing", stage: "watching the video" } as any;
  expect(describeFile(file)).toMatchObject({ state: "waiting", label: "Watching the video" });
});

it("shows at least one second", () => {
  expect([seconds(200), seconds(6400)]).toEqual(["1s", "6s"]);
});

const metrics = {
  spend: 191500,
  impressions: 400000,
  clicks: 5000,
  purchases: 0,
  revenue: 1084100,
  roas: 5.66,
  ctr_percent: 1.25,
  cost_per_purchase: null,
  cpc: 38.3,
  conversion_rate_percent: 0,
};

it("shows how each number was calculated", () => {
  const lines = calculations(metrics);
  expect(lines[0]).toEqual({
    key: "roas",
    name: "ROAS",
    value: "5.66",
    formula: "revenue 1,084,100 ÷ spend 191,500",
  });
  expect(lines[1]).toMatchObject({ key: "ctr", value: "1.25%" });
  expect(lines[2]).toMatchObject({ key: "cost_per_purchase", value: "not possible" });
});

it("lists documents and ad data, but not steps without data", () => {
  const citation = { id: "S1" } as any;
  const step = { type: "tool", id: "t", data: { ads: [] } } as any;
  const turn = {
    answer: "A",
    citations: [citation],
    timeline: [{ type: "thinking", text: "x" }, step, { type: "tool", id: "u", data: null }],
  } as any;
  expect(evidenceOf(turn)).toEqual([
    { kind: "document", citation },
    { kind: "data", step, answer: "A" },
  ]);
  expect(evidenceOf({ citations: [], timeline: [] } as any)).toEqual([]);
});

it.each([
  ["The ROAS is 5.66.", undefined, ["roas"]],
  ["It cost 38.3 per click, with spend of 191500.", undefined, ["cpc", "spend"]],
  ["Spend: PKR 191,500", undefined, ["spend"]],
  ["CTR 1.25%", "roas", ["roas", "ctr"]],
  ["15.66 and 5.667 are other numbers", undefined, ["roas"]], // nothing found: the default
])("shows the metrics used in %j", (answer, metric, keys) => {
  expect([...usedMetrics({ metric, ads: [metrics as any] }, answer)].sort()).toEqual(keys.sort());
});

describe("what an answer used", () => {
  const search = { type: "tool", name: "search_documents", status: "done", files: ["a.pdf", "b.pdf"] };
  const rank = { type: "tool", name: "rank_ads", status: "done", files: [] };
  const cite = { filename: "a.pdf" };
  it.each([
    [[search], [cite, cite], { files: ["a.pdf"], cited: true, adData: false }],
    [[search], [], { files: ["a.pdf", "b.pdf"], cited: false, adData: false }],
    [[rank], [], { files: [], cited: false, adData: true }],
    [[{ ...rank, status: "failed" }], [], { files: [], cited: false, adData: false }],
    [[search, rank], [cite], { files: ["a.pdf"], cited: true, adData: true }],
    [[], [], { files: [], cited: false, adData: false }],
  ])("%#", (timeline, citations, expected) => {
    expect(usedIn({ timeline, citations } as any)).toEqual(expected);
  });
});

it("shows progress only while there is something to wait for", () => {
  const file = { status: "processing", stage: "embedding 20/40", error: null, warning: null } as any;
  expect(describePending({ sent: 0.4, error: null } as any)).toMatchObject({
    label: "Uploading 40%",
    progress: 20,
  });
  expect(describePending({ sent: 0, error: "No" } as any).progress).toBeUndefined();
  expect(describeFile(file)).toMatchObject({
    label: "Creating embeddings 20 of 40",
    progress: 80,
  });
  expect(describeFile({ ...file, stage: null })).toMatchObject({ label: "Waiting" });
  expect(describeFile(file, true).progress).toBeUndefined();
  expect(describeFile({ ...file, status: "ready", chunk_count: 1 })).toMatchObject({
    state: "good",
    label: "Ready · 1 passage",
  });
});

it("copies an answer without citation numbers", () => {
  expect(plainAnswer("Yes [S1][S12]. No [Sale].")).toBe("Yes. No [Sale].");
});
