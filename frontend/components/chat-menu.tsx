"use client";

import * as Dialog from "@radix-ui/react-alert-dialog";
import * as Menu from "@radix-ui/react-dropdown-menu";
import { Ellipsis, Pencil, Trash2 } from "lucide-react";
import { useRef, useState } from "react";

type Props = {
  title: string;
  current: boolean;
  answering: boolean;
  working: boolean;
  onRename: () => void;
  onDelete: () => void;
};

const ITEM =
  "flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 outline-none data-highlighted:bg-hover data-disabled:cursor-default data-disabled:opacity-40";

/** The menu of a chat in the list. */
export function ChatMenu({ title, current, answering, working, onRename, onDelete }: Props) {
  const [asking, setAsking] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  // The name field or the dialog takes the focus; the closing menu must not take it back.
  const focusMoves = useRef(false);

  return (
    <>
      <Menu.Root modal={false} onOpenChange={(open) => open && (focusMoves.current = false)}>
        <Menu.Trigger
          ref={trigger}
          disabled={working}
          aria-label={`Options for ${title}`}
          className={`mr-1 shrink-0 rounded-md p-1.5 text-soft group-hover:opacity-100 hover:bg-line hover:text-ink focus-visible:opacity-100 disabled:pointer-events-none data-[state=open]:bg-line data-[state=open]:text-ink data-[state=open]:opacity-100 pointer-coarse:opacity-100 ${current ? "" : "opacity-0"}`}
        >
          <Ellipsis size={16} />
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Content
            align="start"
            sideOffset={4}
            collisionPadding={8}
            onCloseAutoFocus={(event) => focusMoves.current && event.preventDefault()}
            className="z-40 w-48 rounded-xl border border-line bg-page p-1.5 text-sm shadow-lg"
          >
            <Menu.Item
              className={ITEM}
              onSelect={() => {
                focusMoves.current = true;
                onRename();
              }}
            >
              <Pencil size={14} /> Rename
            </Menu.Item>
            <Menu.Item
              disabled={answering}
              className={`${ITEM} text-bad`}
              onSelect={() => {
                focusMoves.current = true;
                setAsking(true);
              }}
            >
              <Trash2 size={14} /> {answering ? "Stop the answer first" : "Delete"}
            </Menu.Item>
          </Menu.Content>
        </Menu.Portal>
      </Menu.Root>
      <DeleteDialog
        open={asking}
        onOpenChange={setAsking}
        onDelete={onDelete}
        onClosed={() => trigger.current?.focus()}
      />
    </>
  );
}

type DialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onDelete: () => void;
  onClosed: () => void;
};

function DeleteDialog({ open, onOpenChange, onDelete, onClosed }: DialogProps) {
  const button = "rounded-lg px-4 py-2 text-sm font-medium";
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-black/50" />
        <Dialog.Content
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            onClosed();
          }}
          className="fixed top-1/2 left-1/2 z-50 w-[calc(100vw-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-line bg-panel p-5 shadow-xl"
        >
          <Dialog.Title className="text-lg font-semibold">Delete chat?</Dialog.Title>
          <Dialog.Description className="mt-1.5 text-soft">
            This chat and its files will be permanently deleted. This can’t be undone.
          </Dialog.Description>
          <div className="mt-5 flex justify-end gap-2.5">
            <Dialog.Cancel className={`${button} bg-hover hover:bg-line`}>Cancel</Dialog.Cancel>
            <Dialog.Action
              onClick={onDelete}
              className={`${button} border border-bad bg-bad-soft text-bad hover:brightness-110`}
            >
              Delete
            </Dialog.Action>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
