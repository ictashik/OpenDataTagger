/** The GETs of the run screen. Looking never starts or changes work (I5). */
import { api, unwrap, type components } from "@/api/client";

export type RunSummary = components["schemas"]["RunSummary"];
export type RowFilter = "all" | "failed" | "blocked" | "flagged";
export type ColumnSpec = components["schemas"]["ColumnSpec"];
export type RunColumns = components["schemas"]["RunColumnsOut"];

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

/** What the run froze when it started (I2), not what the project holds now. */
export function runColumnsQuery(runId: string) {
  return {
    queryKey: ["cockpit", "columns", runId],
    staleTime: Infinity,
    queryFn: () =>
      unwrap(api.GET("/api/runs/{run_id}/columns", { params: { path: { run_id: runId } } })),
  };
}

/** One block of the input data the run reads, in row order. */
export function runDataQuery(runId: string, block: number, size: number) {
  return {
    queryKey: ["cockpit", "data", runId, block],
    staleTime: Infinity,
    queryFn: () =>
      unwrap(
        api.GET("/api/runs/{run_id}/data", {
          params: { path: { run_id: runId }, query: { offset: block * size, limit: size } },
        }),
      ),
  };
}
