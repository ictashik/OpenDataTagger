/** What a gallery card says about its cell, and what a person may do with it. */
import type { Tone } from "@/components/tone";
import type { GalleryCell, GalleryImage } from "@/features/images/data";

/**
 * The picture on the card: the one the cell holds, else the newest made. A
 * failed cell shows its error instead, so that nothing unseen can be approved.
 */
export function faceOf(item: GalleryCell): GalleryImage | undefined {
  const held = item.images.find((image) => image.id === item.shown);
  if (held || item.status === "failed") return held;
  return item.images.findLast((image) => image.current) ?? item.images.at(-1);
}

/** This generation's pictures first, then those from before a re-run. */
export function candidatesOf(item: GalleryCell): GalleryImage[] {
  return [...item.images].sort((a, b) => Number(b.current) - Number(a.current));
}

/** What the card calls the row: the naming column's value, as in the files. */
export const titleOf = (item: GalleryCell) => item.label ?? `Row ${item.row_idx + 1}`;

export const nameOf = (item: GalleryCell) => `row ${item.row_idx + 1}, ${item.column}`;

export function stateOf(item: GalleryCell): { word: string; tone: Tone } {
  if (item.status === "pending") return { word: "queued", tone: "muted" };
  if (item.status === "leased") return { word: "being made", tone: "working" };
  if (item.status === "cancelled") return { word: "cancelled", tone: "muted" };
  const action = item.review?.action;
  if (action === "edit") return { word: "approved: picture chosen", tone: "ok" };
  if (action === "accept") return { word: "approved", tone: "ok" };
  if (action === "reject") return { word: "rejected", tone: "attention" };
  if (item.status === "failed") return { word: "failed", tone: "failed" };
  if (item.flag) return { word: `needs review: ${item.flag}`, tone: "attention" };
  return { word: "unreviewed", tone: "muted" };
}

const answered = (item: GalleryCell) => item.status === "done" || item.status === "skipped";

export const canRerun = (item: GalleryCell) => answered(item) || item.status === "failed";

export const canReject = (item: GalleryCell) =>
  answered(item) && item.review?.action !== "reject";

export type Approval = { action: "accept" } | { action: "edit"; value: string };

/**
 * What approving the picture on screen sends; null when there is nothing to
 * send. `accept` goes only to a cell nobody reviewed, about the picture it
 * holds: the latest review wins (DESIGN §5), so an `accept` after a choice
 * would put the first picture back. Any other picture, and a rejected one, is
 * chosen by its file, which counts as approved.
 */
export function approvalOf(item: GalleryCell, image: GalleryImage | undefined): Approval | null {
  if (!image || !(answered(item) || item.status === "failed")) return null;
  const holds = image.id === item.shown;
  const action = item.review?.action;
  if (holds && (action === "accept" || action === "edit")) return null;
  if (holds && !action && answered(item)) return { action: "accept" };
  return { action: "edit", value: image.file };
}
