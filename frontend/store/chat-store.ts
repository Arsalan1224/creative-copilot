import { EventStreamContentType, fetchEventSource } from "@microsoft/fetch-event-source";
import { create } from "zustand";

import {
  api,
  ApiError,
  jsonHeaders,
  toApiError,
  type ConversationDetail,
  type Turn,
  type UploadedDocument,
} from "@/lib/api";
import type { Evidence } from "@/lib/evidence";
import { applyEvent, fail, newLiveTurn, type LiveTurn } from "@/lib/live-turn";
import { keys, queryClient } from "@/lib/query-client";
import { splitFiles } from "@/lib/attachments";
import type { PendingUpload } from "@/lib/files";
import { fileProblem } from "@/lib/text";

const LOST = "Connection lost. The text so far is kept.";
const UNREACHABLE = "The server can't be reached. Your question is kept; try again.";
// The server sends a ping every 15 s, so a longer silence means the connection is dead.
const SILENCE_MS = 40_000;
const SETTLE_TRIES = 8;

type State = {
  conversationId: string | null;
  live: Record<string, LiveTurn>;
  pending: PendingUpload[];
  drafts: Record<string, string>; // unsent text per chat
  problem: string | null; // shown above the message box
  source: Evidence | null; // open in the source panel
  open: (id: string | null) => void;
  setDraft: (text: string) => void;
  openSource: (source: Evidence | null) => void;
  submit: () => Promise<void>; // sends the draft
  send: (question: string) => Promise<void>;
  stop: () => void;
  upload: (files: File[]) => Promise<void>;
  dismissUpload: (key: string) => void;
  removeFile: (documentId: string) => Promise<void>;
};

const NEW_CHAT = "new";
const controllers: Record<string, AbortController> = {};
let creating: Promise<string> | null = null;
let uploadCount = 0;

export const useChat = create<State>((set, get) => {
  const patch = (id: string, change: (turn: LiveTurn) => LiveTurn) =>
    set(({ live }) => (live[id] ? { live: { ...live, [id]: change(live[id]) } } : {}));

  const patchUpload = (key: string, change: Partial<PendingUpload>) =>
    set(({ pending }) => ({
      pending: pending.map((entry) => (entry.key === key ? { ...entry, ...change } : entry)),
    }));

  const forget = (id: string) =>
    set(({ live: { [id]: _gone, ...live } }) => ({ live }));

  /** The open chat, created if it is new. Two calls at once create one. */
  const ensureConversation = async (): Promise<string> => {
    const { conversationId } = get();
    if (conversationId) return conversationId;
    creating ??= api
      .createConversation()
      .then(({ id }) => {
        queryClient.setQueryData<ConversationDetail>(keys.conversation(id), {
          id,
          title: null,
          turns: [],
        });
        // Unless the user has opened another chat meanwhile.
        if (get().conversationId === null) {
          const { [NEW_CHAT]: draft = "", ...drafts } = get().drafts;
          set({ conversationId: id, drafts: { ...drafts, [id]: draft } });
          history.replaceState(null, "", `?c=${id}`);
        }
        return id;
      })
      .finally(() => (creating = null));
    return creating;
  };

  const finish = (id: string, turn: Turn) => {
    // A read that started earlier must not overwrite the answer.
    queryClient.cancelQueries({ queryKey: keys.conversation(id) });
    queryClient.setQueryData<ConversationDetail>(keys.conversation(id), (old) =>
      old && { ...old, turns: [...old.turns.filter((t) => t.id !== turn.id), turn] },
    );
    forget(id);
  };

  const stream = async (id: string, question: string) => {
    const controller = (controllers[id] = new AbortController());
    const files = queryClient.getQueryData<UploadedDocument[]>(keys.uploads(id)) ?? [];
    const turns = queryClient.getQueryData<ConversationDetail>(keys.conversation(id))?.turns ?? [];
    const sent = splitFiles(files, turns).unsent.map((file) => file.id);
    set(({ live }) => ({ live: { ...live, [id]: newLiveTurn(question, Date.now(), sent) } }));
    let ended = false;
    let silent = false;
    let timer: ReturnType<typeof setTimeout>;
    const heard = () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        silent = true;
        controller.abort();
      }, SILENCE_MS);
    };
    heard();
    try {
      await fetchEventSource(api.streamUrl(id), {
        method: "POST",
        headers: jsonHeaders(),
        body: JSON.stringify({ text: question }),
        signal: controller.signal,
        openWhenHidden: true, // otherwise the question is asked again after a tab switch
        async onopen(response) {
          if (!response.ok) throw await toApiError(response);
          if (!response.headers.get("content-type")?.startsWith(EventStreamContentType))
            throw new ApiError(UNREACHABLE);
        },
        onmessage({ event, data }) {
          heard();
          if (!event) return; // a ping
          const payload = JSON.parse(data);
          if (event === "done") {
            ended = true;
            finish(id, payload);
            return;
          }
          if (event === "error") ended = true;
          if (event === "start") queryClient.invalidateQueries({ queryKey: keys.conversations });
          patch(id, (turn) => applyEvent(turn, event, payload, Date.now()));
        },
        onclose() {
          if (!ended) throw new Error("closed early");
        },
        onerror(error) {
          throw error; // no automatic resend: it would ask twice
        },
      });
      if (silent) throw new Error("silence");
    } catch (error) {
      const started = get().live[id]?.id !== undefined;
      const message = error instanceof ApiError ? error.message : started ? LOST : UNREACHABLE;
      if (!ended) patch(id, (turn) => fail(turn, message));
    } finally {
      clearTimeout(timer!);
      if (controllers[id] === controller) delete controllers[id];
    }
  };

  return {
    conversationId: null,
    live: {},
    pending: [],
    drafts: {},
    problem: null,
    source: null,

    open: (id) => set({ conversationId: id, source: null, problem: null, pending: [] }),
    openSource: (source) => set({ source }),
    setDraft: (text) =>
      set(({ drafts, conversationId }) => ({
        drafts: { ...drafts, [conversationId ?? NEW_CHAT]: text },
      })),

    submit: async () => {
      const id = get().conversationId ?? NEW_CHAT;
      const question = (get().drafts[id] ?? "").trim();
      if (question) await get().send(question);
    },

    send: async (question) => {
      set({ problem: null });
      let id: string;
      try {
        id = await ensureConversation();
      } catch (error) {
        set({ problem: (error as Error).message }); // the text stays in the box
        return;
      }
      const previous = get().live[id];
      if (previous && previous.state !== "failed") return;
      // A retry leaves the text being written alone.
      set(({ drafts }) =>
        drafts[id]?.trim() === question ? { drafts: { ...drafts, [id]: "" } } : {},
      );
      // The failed turn, if it was saved, comes from the server from now on.
      if (previous) await queryClient.invalidateQueries({ queryKey: keys.conversation(id) });
      await stream(id, question);
    },

    stop: async () => {
      const id = get().conversationId;
      if (!id || !controllers[id]) return;
      controllers[id].abort();
      patch(id, (turn) => ({ ...turn, state: "stopping" }));
      // Closing the connection ends the turn on the server; wait until it is saved.
      const turnId = get().live[id]?.id;
      for (let tries = 0; turnId && tries < SETTLE_TRIES; tries++) {
        await new Promise((resolve) => setTimeout(resolve, 400));
        const detail = await api.getConversation(id).catch(() => null);
        if (!detail) continue;
        queryClient.setQueryData(keys.conversation(id), detail);
        if (detail.turns.some((turn) => turn.id === turnId && turn.status !== "running")) break;
      }
      forget(id);
    },

    upload: async (files) => {
      const items = files.map((file) => ({
        file,
        entry: {
          key: `upload-${uploadCount++}`,
          name: file.name,
          sent: 0,
          error: fileProblem(file),
        } as PendingUpload,
      }));
      set(({ pending }) => ({ pending: [...pending, ...items.map(({ entry }) => entry)] }));
      const valid = items.filter(({ entry }) => !entry.error);
      const chat = valid.length ? ensureConversation() : null;
      for (const { file, entry } of valid) {
        try {
          const id = (await chat)!;
          const document = await api.upload(id, file, (sent) =>
            patchUpload(entry.key, { sent }),
          );
          queryClient.setQueryData<UploadedDocument[]>(keys.uploads(id), (old = []) => [
            document,
            ...old.filter((other) => other.id !== document.id),
          ]);
          // It is here already, so its preview does not have to be loaded.
          // A copy, because the file on the disk may be moved or changed meanwhile.
          const copy = await file.arrayBuffer().catch(() => null);
          if (copy) queryClient.setQueryData(keys.file(id, document.id), new Blob([copy], { type: file.type }));
          get().dismissUpload(entry.key);
        } catch (error) {
          patchUpload(entry.key, { error: (error as Error).message });
        }
      }
    },

    removeFile: async (documentId) => {
      const id = get().conversationId;
      if (!id) return;
      await api.removeFile(id, documentId);
      if (get().conversationId === id) set({ source: null }); // it may show this file
      queryClient.removeQueries({ queryKey: ["source", id] });
      queryClient.removeQueries({ queryKey: keys.file(id, documentId) });
      queryClient.setQueryData<UploadedDocument[]>(keys.uploads(id), (old = []) =>
        old.filter((file) => file.id !== documentId),
      );
      await queryClient.invalidateQueries({ queryKey: keys.uploads(id) });
    },

    dismissUpload: (key) =>
      set(({ pending }) => ({ pending: pending.filter((entry) => entry.key !== key) })),
  };
});

export const useDraft = () => useChat((s) => s.drafts[s.conversationId ?? NEW_CHAT] ?? "");
export const useLiveTurn = () =>
  useChat((s) => (s.conversationId ? s.live[s.conversationId] : undefined));
export const useLiveIn = (id: string) =>
  useChat((s) => s.live[id] !== undefined && s.live[id].state !== "failed");
