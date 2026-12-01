"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api } from "@/lib/api";
import { keys } from "@/lib/query-client";

type Props = { conversationId: string; documentId: string; start: number };

/** The video, waiting at the cited moment. It is loaded first: a plain address can't send the
 *  visitor's id. It does not start by itself, because it has sound. */
export function VideoPlayer({ conversationId, documentId, start }: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [unplayable, setUnplayable] = useState(false);
  const file = useQuery({
    queryKey: keys.file(conversationId, documentId),
    queryFn: () => api.getFile(conversationId, documentId),
    staleTime: Infinity,
  });

  useEffect(() => {
    if (!file.data) return;
    // MOV and MP4 are nearly the same inside, but browsers may refuse the name "quicktime".
    const url = URL.createObjectURL(new Blob([file.data], { type: "video/mp4" }));
    setUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [file.data]);

  const goToMoment = () => {
    if (video.current) video.current.currentTime = start;
  };
  useEffect(goToMoment, [start]);

  if (file.isError)
    return (
      <p role="alert" className="text-sm text-bad">
        The video can&apos;t be loaded.{" "}
        <button className="underline" onClick={() => file.refetch()}>
          Retry
        </button>
      </p>
    );
  if (unplayable)
    return (
      <p role="alert" className="text-sm text-warn">
        This browser can&apos;t play this video. Open the original, or upload it as MP4 (H.264).
      </p>
    );
  if (!url) return <p className="text-sm text-soft">Loading the video…</p>;
  return (
    <video
      ref={video}
      src={url}
      controls
      playsInline
      preload="auto"
      aria-label="The video of this source"
      className="max-h-[40vh] w-full rounded-lg bg-black"
      onLoadedMetadata={goToMoment}
      onError={() => setUnplayable(true)}
    />
  );
}
