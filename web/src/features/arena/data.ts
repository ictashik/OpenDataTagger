/** What the arena screens ask the server, the keys they cache it under, and the numbers' words. */
import { api, unwrap, type components } from "@/api/client";
import { formatDuration } from "@/lib/format";

export type Report = components["schemas"]["ReportOut"];
export type Contender = components["schemas"]["ContenderOut"];
export type Score = components["schemas"]["ScoreOut"];
export type Row = components["schemas"]["ArenaRow"];
export type Answer = components["schemas"]["AnswerOut"];

export const arenaKeys = {
  list: (projectId: string) => ["projects", projectId, "arenas"] as const,
  one: (arenaId: string) => ["arenas", arenaId] as const,
  rows: (arenaId: string, offset: number, finished: boolean) =>
    ["arenas", arenaId, "rows", offset, finished] as const,
};

// The casts name the schema's own types: the client widens a fixed pair to a list.
export const arenaQuery = (arenaId: string) => ({
  queryKey: arenaKeys.one(arenaId),
  queryFn: () =>
    unwrap(
      api.GET("/api/arenas/{arena_id}", { params: { path: { arena_id: arenaId } } }),
    ) as Promise<Report>,
});

export const arenasQuery = (projectId: string) => ({
  queryKey: arenaKeys.list(projectId),
  queryFn: () =>
    unwrap(
      api.GET("/api/projects/{project_id}/arenas", {
        params: { path: { project_id: projectId } },
      }),
    ) as Promise<Report[]>,
});

export const percentage = (share: number | null) =>
  share === null ? "—" : `${(share * 100).toFixed(1)}%`;

export const interval = (bounds: [number, number] | null) =>
  bounds === null ? "—" : `${percentage(bounds[0])}–${percentage(bounds[1])}`;

export const seconds = (value: number | null) =>
  value === null
    ? "—"
    : value < 60
      ? `${value.toFixed(value < 10 ? 2 : 1)} s`
      : formatDuration(value);

export const over = (status: string) =>
  status === "finished" || status === "finished_with_errors" || status === "stopped";

/**
 * Whether the two best contenders' 95% intervals overlap against this gold: the
 * rows labelled so far cannot tell them apart.
 */
export function tooClose(report: Report): boolean {
  const source = report.human_gold > 0 ? "human" : "agent";
  const [first, second] = report.contenders.map((c) => c[source]?.interval ?? null);
  return !!first && !!second && first[0] <= second[1] && second[0] <= first[1];
}
