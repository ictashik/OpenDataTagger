/**
 * The quiet light behind a cell. On a cell being answered it crosses in the
 * time the last call took; on a cell just answered it fades, quickly after a
 * quick call. It adds nothing the cell's words do not say.
 */
import { useState, type CSSProperties } from "react";
import type { Activity } from "./activity";
import type { CellView } from "./cellStore";
import "./light.css";

/** A faster cross than this is a flicker. */
const SHORTEST_MS = 450;

/** Quicker calls burn a little brighter: 1 up to a second, 0.6 from 30 s. */
export function strength(callMs: number): number {
  const slow = Math.log10(Math.max(1, callMs / 1000)) / Math.log10(30);
  return 1 - 0.4 * Math.min(1, slow);
}

function Light({
  kind,
  since,
  ms,
}: {
  kind: "crossing" | "waiting" | "answered";
  since: number;
  ms: number;
}) {
  // Where it is by now, so a row scrolled back into view carries on.
  const [elapsed] = useState(() => performance.now() - since);
  const style = {
    "--light-time": `${Math.round(ms)}ms`,
    "--light-from": `${Math.round(-elapsed)}ms`,
    "--light-strength": kind === "waiting" ? 0.6 : strength(ms).toFixed(2),
  } as CSSProperties;
  return <span aria-hidden data-light={kind} className={`cell-light cell-light-${kind}`} style={style} />;
}

export function CellLight({ cell, activity }: { cell: CellView; activity: Activity }) {
  if (cell.status === "leased") {
    const { since, expectedMs } = activity.working(cell);
    return (
      <Light
        key={since}
        kind={expectedMs === null ? "waiting" : "crossing"}
        since={since}
        ms={Math.max(SHORTEST_MS, expectedMs ?? 2_400)}
      />
    );
  }
  const answer = activity.answered(cell.id);
  if (!answer) return null;
  const ms = Math.min(2_400, Math.max(700, answer.elapsedMs));
  return <Light key={answer.at} kind="answered" since={answer.at} ms={ms} />;
}
