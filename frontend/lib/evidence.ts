import type { AdData, Citation, Metrics, ToolStep, Turn } from "./api";

/** Where a part of an answer came from: words in a file, or rows of the ad database. */
export type Evidence =
  | { kind: "document"; citation: Citation }
  | { kind: "data"; step: ToolStep & { data: AdData }; answer: string };

export function evidenceOf(turn: Pick<Turn, "answer" | "citations" | "timeline">): Evidence[] {
  const documents = turn.citations.map((citation) => ({ kind: "document" as const, citation }));
  const data = turn.timeline
    .filter((step): step is ToolStep & { data: AdData } => step.type === "tool" && !!step.data)
    .map((step) => ({ kind: "data" as const, step, answer: turn.answer }));
  return [...documents, ...data];
}

/** What a turn used. Files that were searched but not cited count only if none was cited. */
export function usedIn({ timeline, citations }: Pick<Turn, "timeline" | "citations">) {
  const steps = timeline.filter((step): step is ToolStep => step.type === "tool");
  const cited = [...new Set(citations.map((citation) => citation.filename))];
  const searched = [...new Set(steps.flatMap((step) => step.files ?? []))];
  return {
    files: cited.length > 0 ? cited : searched,
    cited: cited.length > 0,
    adData: steps.some((step) => !step.name.includes("document") && step.status === "done"),
  };
}

const number = (value: number) => value.toLocaleString("en-US", { maximumFractionDigits: 2 });
const value = (amount: number | null, unit = "") =>
  amount === null ? "not possible" : number(amount) + unit;

/** Every metric with the numbers it was calculated from, so the reader can check it. */
export function calculations(m: Metrics) {
  const divide = (topName: string, top: number, bottomName: string, bottom: number) =>
    `${topName} ${number(top)} ÷ ${bottomName} ${number(bottom)}`;
  return [
    {
      key: "roas",
      name: "ROAS",
      value: value(m.roas),
      formula: divide("revenue", m.revenue, "spend", m.spend),
    },
    {
      key: "ctr",
      name: "CTR",
      value: value(m.ctr_percent, "%"),
      formula: divide("clicks", m.clicks, "impressions", m.impressions),
    },
    {
      key: "cost_per_purchase",
      name: "Cost per purchase",
      value: value(m.cost_per_purchase),
      formula: divide("spend", m.spend, "purchases", m.purchases),
    },
    {
      key: "cpc",
      name: "Cost per click",
      value: value(m.cpc),
      formula: divide("spend", m.spend, "clicks", m.clicks),
    },
    {
      key: "conversion_rate",
      name: "Conversion rate",
      value: value(m.conversion_rate_percent, "%"),
      formula: divide("purchases", m.purchases, "clicks", m.clicks),
    },
    ...(["spend", "revenue", "impressions", "clicks", "purchases"] as const).map((key) => ({
      key,
      name: key[0].toUpperCase() + key.slice(1),
      value: value(m[key]),
      formula: "",
    })),
  ];
}

/** The metrics an answer is about. The reader sees these first, and the rest only on request. */
export function usedMetrics(data: AdData, answer: string): Set<string> {
  const used = new Set(data.metric ? [data.metric] : []);
  const plain = answer.replaceAll(",", "");
  for (const row of [...(data.ads ?? []), ...(data.groups ?? [])])
    for (const line of calculations(row)) {
      const text = line.value.replaceAll(",", "").replace(".", "\\.");
      if (new RegExp(`(?<![\\d.])${text}(?![\\d]|\\.\\d)`).test(plain)) used.add(line.key);
    }
  return used.size > 0 ? used : new Set(["roas"]);
}

export function launchDates({ launched_from: from, launched_to: to }: AdData): string | null {
  if (from === undefined) return null; // asked for by id
  if (from && to) return `Launched ${from} to ${to}`;
  if (from) return `Launched from ${from}`;
  return to ? `Launched until ${to}` : "All launch dates";
}
