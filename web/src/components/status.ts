/* Words and tones for the states of DESIGN §6 and §11. */
import type { Tone } from "./tone";

type Info = { label: string; tone: Tone };

export const RUN_STATUS = {
  draft: { label: "preparing", tone: "working" },
  running: { label: "running", tone: "working" },
  paused: { label: "paused", tone: "muted" },
  waiting: { label: "waiting", tone: "attention" },
  finished: { label: "finished", tone: "ok" },
  finished_with_errors: { label: "finished with errors", tone: "failed" },
  stopped: { label: "stopped", tone: "muted" },
} satisfies Record<string, Info>;

export const CELL_STATUS = {
  pending: { label: "queued", tone: "muted" },
  leased: { label: "tagging", tone: "working" },
  done: { label: "done", tone: "ok" },
  skipped: { label: "skipped", tone: "muted" },
  failed: { label: "failed", tone: "failed" },
  cancelled: { label: "cancelled", tone: "muted" },
  blocked: { label: "blocked", tone: "attention" },
  flagged: { label: "needs review", tone: "attention" },
} satisfies Record<string, Info>;

export const MACHINE_STATE = {
  working: { label: "working", tone: "working" },
  idle: { label: "idle", tone: "muted" },
  drained: { label: "drained", tone: "muted" },
  down: { label: "down", tone: "failed" },
  not_allowed: { label: "not allowed", tone: "muted" },
} satisfies Record<string, Info>;

const KINDS = { run: RUN_STATUS, cell: CELL_STATUS, machine: MACHINE_STATE };

export type StatusKind = keyof typeof KINDS;

/** An unknown state is shown as the server spelled it, never hidden. */
export function statusInfo(kind: StatusKind, status: string): Info {
  return (
    (KINDS[kind] as Record<string, Info>)[status] ?? {
      label: status.replaceAll("_", " "),
      tone: "muted",
    }
  );
}
