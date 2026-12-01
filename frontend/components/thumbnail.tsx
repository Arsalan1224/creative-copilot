"use client";

import { useQuery } from "@tanstack/react-query";
import { FileText, Film, Play } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api } from "@/lib/api";
import { keys } from "@/lib/query-client";
import { isVideo } from "@/lib/text";

const PDF_WIDTH = 480;
const TEXT_BYTES = 1500;

type Props = { conversationId: string; documentId: string; filename: string };

/** The first page of a PDF, a picture of a video, the first lines of a text. An icon until it is
 *  there, and if it can't be shown. Loaded only when it is on the screen. */
export function Thumbnail({ conversationId, documentId, filename }: Props) {
  const [seen, setSeen] = useState(false);
  const [failed, setFailed] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const file = useQuery({
    queryKey: keys.file(conversationId, documentId),
    queryFn: () => api.getFile(conversationId, documentId),
    staleTime: Infinity,
    enabled: seen,
  });

  useEffect(() => {
    if (!box.current) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) setSeen(true);
    });
    observer.observe(box.current);
    return () => observer.disconnect();
  }, []);

  const Icon = isVideo(filename) ? Film : FileText;
  const props = { onFail: () => setFailed(true) };
  return (
    <div ref={box} className="grid size-full place-items-center bg-hover">
      {!file.data || failed ? (
        <Icon size={32} className="text-soft" />
      ) : isVideo(filename) ? (
        <VideoPicture file={file.data} {...props} />
      ) : filename.toLowerCase().endsWith(".pdf") ? (
        <PdfPage file={file.data} {...props} />
      ) : (
        <TextStart file={file.data} {...props} />
      )}
    </div>
  );
}

type PreviewProps = { file: Blob; onFail: () => void };

function VideoPicture({ file, onFail }: PreviewProps) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    const url = URL.createObjectURL(new Blob([file], { type: "video/mp4" }));
    setUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);
  if (!url) return null;
  return (
    <div className="relative size-full">
      <video
        src={url}
        muted
        playsInline
        preload="metadata"
        tabIndex={-1}
        aria-hidden
        className="size-full bg-black object-cover"
        // The first picture of a video is often black.
        onLoadedMetadata={({ currentTarget: v }) => (v.currentTime = Math.min(1, v.duration / 2))}
        onError={onFail}
      />
      <span className="absolute inset-0 grid place-items-center">
        <span className="rounded-full bg-black/55 p-2.5 text-white">
          <Play size={18} fill="currentColor" />
        </span>
      </span>
    </div>
  );
}

function PdfPage({ file, onFail }: PreviewProps) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    let gone = false;
    let close = () => {};
    (async () => {
      const pdfjs = await loadPdfjs();
      const task = pdfjs.getDocument({ data: await file.arrayBuffer() });
      close = () => void task.destroy();
      const page = await (await task.promise).getPage(1);
      if (gone || !canvas.current) return;
      const { width } = page.getViewport({ scale: 1 });
      const viewport = page.getViewport({ scale: PDF_WIDTH / width });
      canvas.current.width = viewport.width;
      canvas.current.height = viewport.height;
      await page.render({ canvas: canvas.current, viewport }).promise;
    })().catch(() => !gone && onFail());
    return () => {
      gone = true;
      close();
    };
  }, [file]);
  return <canvas ref={canvas} aria-hidden className="size-full bg-white object-cover object-top" />;
}

function TextStart({ file, onFail }: PreviewProps) {
  const [text, setText] = useState("");
  useEffect(() => {
    let gone = false;
    file
      .slice(0, TEXT_BYTES)
      .text()
      .then((text) => !gone && setText(text), onFail);
    return () => {
      gone = true;
    };
  }, [file]);
  return (
    <div
      aria-hidden
      className="size-full overflow-hidden bg-white p-3 text-left text-[0.6rem] leading-snug break-words whitespace-pre-wrap text-zinc-700"
    >
      {text}
    </div>
  );
}

let pdfjs: Promise<typeof import("pdfjs-dist")> | null = null;

/** Only when the first PDF is shown: it is large. */
function loadPdfjs() {
  pdfjs ??= (async () => {
    const lib = await import("pdfjs-dist");
    // As a blob, because some hosts serve .mjs files under a name that browsers refuse.
    const address = new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url);
    const code = await (await fetch(address)).blob();
    lib.GlobalWorkerOptions.workerSrc = URL.createObjectURL(
      new Blob([code], { type: "text/javascript" }),
    );
    return lib;
  })();
  pdfjs.catch(() => (pdfjs = null)); // the next one tries again
  return pdfjs;
}
