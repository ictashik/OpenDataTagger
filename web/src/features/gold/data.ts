/** What the gold screens ask the server, and the keys they cache it under. */
import { api, unwrap, type components } from "@/api/client";
import { keys } from "@/features/projects/data";

export type Column = components["schemas"]["ColumnOut"];
export type Gold = components["schemas"]["GoldOut"];
export type GoldLabel = components["schemas"]["LabelOut"];
export type Changes = components["schemas"]["ChangesOut"];
export type QueueRow = components["schemas"]["QueueRow"];

export const goldKeys = {
  gold: (projectId: string, columnId: string) => ["projects", projectId, "gold", columnId] as const,
  queue: (projectId: string, columnId: string, round: number) =>
    ["projects", projectId, "gold-queue", columnId, round] as const,
};

export const columnsQuery = (projectId: string) => ({
  queryKey: keys.columns(projectId),
  queryFn: () =>
    unwrap(
      api.GET("/api/projects/{project_id}/columns", {
        params: { path: { project_id: projectId } },
      }),
    ),
});

export const goldQuery = (projectId: string, columnId: string) => ({
  queryKey: goldKeys.gold(projectId, columnId),
  queryFn: () =>
    unwrap(
      api.GET("/api/projects/{project_id}/gold", {
        params: { path: { project_id: projectId }, query: { column_id: columnId } },
      }),
    ),
});

/** `value: null` removes a row's label. The labels are of `datasetId`, the
 * data they were given for: the server refuses one that is not the project's. */
export const saveLabels = (
  projectId: string,
  columnId: string,
  labels: { row: number; value: string | null }[],
  datasetId: string,
) =>
  unwrap(
    api.POST("/api/projects/{project_id}/gold", {
      params: { path: { project_id: projectId } },
      body: { column_id: columnId, labels, dataset_id: datasetId },
    }),
  );

/** How many labels are a person's and how many an agent's. */
export function bySource(labels: GoldLabel[]): { human: number; agent: number } {
  const agent = labels.filter((label) => label.source === "agent").length;
  return { human: labels.length - agent, agent };
}
