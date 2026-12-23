/** Which changes of a run are worth a browser notification (T27). */
import type { components } from "@/api/client";

export type StatusRun = components["schemas"]["StatusRun"];
export type Seen = ReadonlyMap<string, StatusRun["status"]>;

export interface News {
  runId: string;
  title: string;
  body: string;
}

/** What happened to a run, or nothing: what a person does is not news to them. */
function happened(run: StatusRun): string | null {
  if (run.status === "finished") return "finished";
  if (run.status === "finished_with_errors") return "finished with errors";
  if (run.status === "waiting") return "is waiting";
  // The engine pauses a run for a reason; a person pauses it without one.
  return run.status === "paused" && run.wait_reason ? "was paused" : null;
}

function body(run: StatusRun): string {
  if (run.status === "waiting" || run.status === "paused") return run.wait_reason ?? "";
  const { total, done, skipped, failed } = run.counts;
  const failures = failed > 0 ? `, ${failed} failed` : "";
  return `${done + skipped} of ${total} cells answered${failures}`;
}

/**
 * The runs that changed since `before`. A run not seen then counts only if it
 * finished after `since`: deleting a newer run brings an old one back into view.
 */
export function newsOf(before: Seen, runs: readonly StatusRun[], since: number): News[] {
  return runs.flatMap((run) => {
    const event = happened(run);
    const known = before.get(run.id);
    if (!event || known === run.status) return [];
    if (known === undefined && run.finished_at && Date.parse(run.finished_at) < since) return [];
    return [
      { runId: run.id, title: `${run.project_name}: run ${run.number} ${event}`, body: body(run) },
    ];
  });
}
