import { CircleAlert, CircleCheck, FileText, LoaderCircle, X } from "lucide-react";

import type { FileState } from "@/lib/files";

const COLORS = { good: "text-good", waiting: "text-soft", bad: "text-bad", warn: "text-warn" };

type Props = FileState & { name: string; onRemove?: () => void; removing?: boolean };

export function FileChip({ name, state, label, detail, progress, onRemove, removing }: Props) {
  return (
    <li className="relative max-w-full overflow-hidden rounded-xl border border-line bg-panel px-3 py-1.5 text-sm">
      <div className="flex items-center gap-2">
        <FileText size={15} className="shrink-0 text-soft" />
        <span className="max-w-52 truncate" title={name}>
          {name}
        </span>
        <span className={`flex items-center gap-1 text-xs font-medium ${COLORS[state]}`}>
          {state === "waiting" && <LoaderCircle size={13} className="animate-spin" />}
          {state === "good" && <CircleCheck size={13} />}
          {(state === "bad" || state === "warn") && <CircleAlert size={13} />}
          {label}
        </span>
        {onRemove && (
          <button
            aria-label={`Remove ${name}`}
            title="Remove from this chat"
            disabled={removing}
            className="-mr-1 rounded-md p-1 text-soft hover:bg-hover hover:text-ink disabled:opacity-40"
            onClick={onRemove}
          >
            <X size={14} />
          </button>
        )}
      </div>
      {detail && <p className={`mt-0.5 max-w-md text-xs ${COLORS[state]}`}>{detail}</p>}
      {progress !== undefined && (
        <div
          role="progressbar"
          aria-label={`${name}: ${label}`}
          aria-valuenow={progress}
          className="absolute inset-x-0 bottom-0 h-1 bg-line"
        >
          <div
            className="h-full bg-accent transition-[width] duration-300"
            style={{ width: `${progress}%` }}
          />
        </div>
      )}
    </li>
  );
}
