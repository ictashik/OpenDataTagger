/** The GETs of the run screen. Looking never starts or changes work (I5). */
import { api, unwrap, type components } from "@/api/client";

export type RunSummary = components["schemas"]["RunSummary"];
export type RowFilter = "all" | "failed" | "blocked" | "flagged";
export type ColumnOut = components["schemas"]["ColumnOut"];

/** The most row numbers one request returns. */
const INDEX_PAGE = 100_000;

export const runKey = (runId: string) => ["cockpit", "run", runId] as const;
export const rowsKey = (runId: string, filter: RowFilter) =>
  ["cockpit", "rows", runId, filter] as const;

export function fetchRun(runId: string): Promise<RunSummary> {
  return unwrap(api.GET("/api/runs/{run_id}", { params: { path: { run_id: runId } } }));
}

export function fetchCells(runId: string, from: number, to: number) {
  return unwrap(
    api.GET("/api/runs/{run_id}/cells", {
      params: { path: { run_id: runId }, query: { row_from: from, row_to: to } },
    }),
  );
}

/** Every matching row number, in row order. 100,000 of them are about 600 KB. */
export async function fetchRowIndex(
  runId: string,
  filter: RowFilter,
  signal?: AbortSignal,
): Promise<number[]> {
  const rows: number[] = [];
  for (;;) {
    const page = await unwrap(
      api.GET("/api/runs/{run_id}/rows", {
        params: { path: { run_id: runId }, query: { filter, offset: rows.length, limit: INDEX_PAGE } },
        signal,
      }),
    );
    for (const index of page.row_idx) rows.push(index);
    if (page.row_idx.length === 0 || rows.length >= page.total) return rows;
  }
}

export function projectQuery(projectId: string | undefined) {
  return {
    queryKey: ["cockpit", "project", projectId],
    enabled: projectId !== undefined,
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}", { params: { path: { project_id: projectId! } } }),
      ),
  };
}

export function columnsQuery(projectId: string | undefined) {
  return {
    queryKey: ["cockpit", "columns", projectId],
    enabled: projectId !== undefined,
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/columns", {
          params: { path: { project_id: projectId! } },
        }),
      ),
  };
}

/** One block of the input data, in dataset row order. */
export function inputRowsQuery(projectId: string | undefined, block: number, size: number) {
  return {
    queryKey: ["cockpit", "data", projectId, block],
    enabled: projectId !== undefined,
    staleTime: Infinity,
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/rows", {
          params: {
            path: { project_id: projectId! },
            query: { offset: block * size, limit: size },
          },
        }),
      ),
  };
}
