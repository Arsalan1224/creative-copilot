import { api } from "./api";

/** Shows the original in a new tab. A plain link can't send the visitor's id, so the file is
 *  loaded first. `place` is the part after "#": a page or a second. */
export async function openOriginal(conversationId: string, documentId: string, place = "") {
  const tab = window.open("", "_blank"); // now: after waiting, the browser would block it
  if (!tab) throw new Error("Your browser blocked the new tab. Please allow pop-ups.");
  tab.opener = null;
  try {
    const url = URL.createObjectURL(playable(await api.getFile(conversationId, documentId)));
    tab.location.replace(url + place);
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (error) {
    tab.close();
    throw error;
  }
}

/** MOV and MP4 are nearly the same inside, but browsers may refuse the name "quicktime". */
export function playable(file: Blob): Blob {
  return file.type.startsWith("video/") ? new Blob([file], { type: "video/mp4" }) : file;
}
