"use client";

import * as Menu from "@radix-ui/react-dropdown-menu";
import { ArrowUp, Paperclip, Square, Upload } from "lucide-react";
import { useLayoutEffect, useRef } from "react";

import { NewFiles } from "./new-files";
import type { Turn } from "@/lib/api";
import { ACCEPTED, MAX_UPLOAD_MB, MAX_VIDEO_MB } from "@/lib/text";
import { useChat, useDraft } from "@/store/chat-store";

const MAX_CHARS = 4000;

type Props = { busy: boolean; canStop: boolean; turns: Turn[] };

export function MessageInput({ busy, canStop, turns }: Props) {
  const draft = useDraft();
  const { setDraft, submit, stop, upload } = useChat.getState();
  const problem = useChat((s) => s.problem);
  const uploading = useChat((s) => s.pending.some((file) => !file.error));
  const box = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);

  const left = MAX_CHARS - draft.trim().length;
  const canSend = !busy && !uploading && draft.trim() !== "" && left >= 0;

  // Grows with the text.
  useLayoutEffect(() => {
    if (!box.current) return;
    box.current.style.height = "auto";
    box.current.style.height = `${Math.min(box.current.scrollHeight, 200)}px`;
  }, [draft]);

  return (
    <div className="text-left">
      <NewFiles turns={turns} />
      {problem && (
        <p role="alert" className="mb-2 rounded-xl bg-bad-soft px-4 py-2.5 text-sm text-bad">
          {problem}
        </p>
      )}
      <form
        className="flex items-end gap-2 rounded-3xl border border-line bg-page p-3 shadow-[0_2px_12px_rgb(0_0_0/0.06)] focus-within:border-accent"
        onSubmit={(event) => {
          event.preventDefault();
          if (canSend) submit();
        }}
      >
        <input
          ref={picker}
          type="file"
          multiple
          hidden
          accept={ACCEPTED.join(",")}
          onChange={(event) => {
            upload([...(event.target.files ?? [])]);
            event.target.value = ""; // so the same file can be chosen again
          }}
        />
        <UploadMenu onUpload={() => picker.current?.click()} />
        <textarea
          ref={box}
          rows={1}
          autoFocus
          value={draft}
          aria-label="Message"
          placeholder="Message Creative Copilot…"
          className="max-h-[200px] flex-1 resize-none self-center bg-transparent py-1.5 outline-none placeholder:text-soft"
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
            event.preventDefault();
            if (canSend) submit();
          }}
        />
        {left < 200 && (
          <span className={`self-center text-xs ${left < 0 ? "text-bad" : "text-soft"}`}>
            {left}
          </span>
        )}
        {busy ? (
          <button
            type="button"
            aria-label="Stop answering"
            disabled={!canStop}
            onClick={stop}
            className="rounded-xl bg-ink p-2.5 text-page disabled:opacity-40"
          >
            <Square size={20} fill="currentColor" strokeWidth={0} />
          </button>
        ) : (
          <button
            aria-label="Send"
            title={uploading ? "Waiting for the upload" : undefined}
            disabled={!canSend}
            className="rounded-xl bg-accent p-2.5 text-page disabled:bg-line disabled:text-soft"
          >
            <ArrowUp size={20} />
          </button>
        )}
      </form>
    </div>
  );
}

function UploadMenu({ onUpload }: { onUpload: () => void }) {
  return (
    <Menu.Root modal={false}>
      <Menu.Trigger
        type="button"
        aria-label="Attach files"
        className="rounded-xl p-2.5 text-soft hover:bg-hover data-[state=open]:bg-hover data-[state=open]:text-ink"
      >
        <Paperclip size={20} />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content
          side="top"
          align="start"
          sideOffset={10}
          collisionPadding={8}
          className="z-40 w-72 rounded-2xl border border-line bg-panel p-1.5 shadow-lg"
        >
          <Menu.Item
            onSelect={onUpload}
            className="flex cursor-pointer items-center gap-3 rounded-xl px-3 py-2.5 outline-none data-highlighted:bg-hover"
          >
            <Upload size={18} className="shrink-0" />
            <span>
              Upload files
              <span className="block text-xs text-soft">
                PDF, TXT or MD, up to {MAX_UPLOAD_MB} MB each
              </span>
              <span className="block text-xs text-soft">
                Video: MP4 or MOV, up to {MAX_VIDEO_MB} MB, 3 min
              </span>
            </span>
          </Menu.Item>
          <p className="px-3 pt-1 pb-2 text-xs text-soft">You can also drop files on the page.</p>
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}
