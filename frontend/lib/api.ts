export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type Metrics = {
  spend: number;
  impressions: number;
  clicks: number;
  purchases: number;
  revenue: number;
  roas: number | null;
  ctr_percent: number | null;
  cost_per_purchase: number | null;
  cpc: number | null;
  conversion_rate_percent: number | null;
};
export type Ad = Metrics & {
  ad_id: string;
  ad_name: string;
  campaign: string;
  hook: string;
  cta: string;
  launched_on: string;
};
export type Group = Metrics & { group: string; ads: number };

/** What the ad database returned for one step. */
export type AdData = {
  metric?: string;
  launched_from?: string | null;
  launched_to?: string | null;
  ads?: Ad[];
  groups?: Group[];
};

export type ToolStep = {
  type: "tool";
  id: string;
  name: string;
  label: string;
  status: "running" | "done" | "failed" | "stopped";
  summary: string | null;
  args?: Record<string, unknown>;
  duration_ms?: number;
  files?: string[]; // looked into by this step
  data?: AdData | null; // saved turns only
};
export type Step = { type: "thinking"; text: string } | ToolStep;

export type Citation = {
  id: string;
  chunk_id: string;
  document_id: string;
  filename: string;
  location: string;
  section: string | null;
  snippet: string;
  quotes: string[];
};

export type Turn = {
  id: string;
  question: string;
  status: "running" | "done" | "error" | "interrupted";
  answer: string;
  timeline: Step[];
  citations: Citation[];
  error: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost: number | null; // on the paid plan
  thinking_ms: number | null;
  latency_ms: number | null;
  created_at: string;
};

export type Conversation = { id: string; title: string | null };
export type ConversationDetail = Conversation & { turns: Turn[] };

export type UploadedDocument = {
  id: string;
  filename: string;
  status: "queued" | "processing" | "ready" | "failed";
  stage: string | null;
  error: string | null;
  warning: string | null;
  chunk_count: number | null;
  created_at: string;
};

export type Source = {
  document_id: string;
  filename: string;
  media_type: string;
  location: string;
  location_start: number;
  section: string | null;
  before: string;
  text: string;
  after: string;
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status = 0, // 0: the API could not be reached
  ) {
    super(message);
  }
}

const UNREACHABLE = "The server can't be reached. Check your connection and try again.";

/** The API always sends a message for people. A host in front of it may not. */
function errorFrom(body: any, status: number): ApiError {
  return new ApiError(body?.error?.message ?? "Something went wrong. Please try again.", status);
}

export async function toApiError(response: Response): Promise<ApiError> {
  return errorFrom(await response.json().catch(() => null), response.status);
}

/** Like request(), but reports how much has been sent (0 to 1), which fetch can't. */
function sendFile(path: string, file: File, onSent: (part: number) => void) {
  return new Promise<UploadedDocument>((resolve, reject) => {
    const body = new FormData();
    body.append("file", file);
    const call = new XMLHttpRequest();
    call.open("POST", API_URL + path);
    call.responseType = "json";
    call.upload.onprogress = ({ loaded, total }) => total > 0 && onSent(loaded / total);
    call.onload = () =>
      call.status < 300 ? resolve(call.response) : reject(errorFrom(call.response, call.status));
    call.onerror = () => reject(new ApiError(UNREACHABLE));
    call.send(body);
  });
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(API_URL + path, init).catch(() => {
    throw new ApiError(UNREACHABLE);
  });
  if (!response.ok) throw await toApiError(response);
  return response.status === 204 ? (undefined as T) : response.json();
}

/** A random id kept in this browser, so the list shows only its own chats. Not a login. */
function visitorHeaders(): Record<string, string> {
  let id = localStorage.getItem("visitor-id");
  if (!id) {
    id = crypto.randomUUID();
    localStorage.setItem("visitor-id", id);
  }
  return { "X-Visitor-Id": id };
}

const chat = (id: string) => `/conversations/${id}`;

export const api = {
  listConversations: () =>
    request<Conversation[]>("/conversations", { headers: visitorHeaders() }),
  createConversation: () =>
    request<Conversation>("/conversations", { method: "POST", headers: visitorHeaders() }),
  getConversation: (id: string) => request<ConversationDetail>(chat(id)),
  renameConversation: (id: string, title: string) =>
    request<Conversation>(chat(id), {
      method: "PATCH",
      headers: { ...visitorHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    }),
  deleteConversation: (id: string) =>
    request<void>(chat(id), { method: "DELETE", headers: visitorHeaders() }),
  listUploads: (id: string) => request<UploadedDocument[]>(`${chat(id)}/uploads`),
  getSource: (id: string, chunkId: string) => request<Source>(`${chat(id)}/sources/${chunkId}`),
  upload: (id: string, file: File, onSent: (part: number) => void) =>
    sendFile(`${chat(id)}/uploads`, file, onSent),
  removeFile: (id: string, documentId: string) =>
    request<void>(`${chat(id)}/uploads/${documentId}`, {
      method: "DELETE",
      headers: visitorHeaders(),
    }),
  streamUrl: (id: string) => `${API_URL}${chat(id)}/messages/stream`,
  fileUrl: (id: string, documentId: string) => `${API_URL}${chat(id)}/uploads/${documentId}/file`,
};
