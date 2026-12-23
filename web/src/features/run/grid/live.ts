/**
 * Keeps one run screen current: the summary, the cells in view, one event
 * stream, and the actions on the run.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { api, unwrap } from "@/api/client";
import { useEventStream, type StreamStatus } from "@/api/sse";
import { blockOf, CellStore, type CellView } from "./cellStore";
import { fetchCells, fetchRowIndex, fetchRun, rowsKey, runKey, type RunSummary } from "./queries";

export type RunAction = "pause" | "resume" | "stop" | "retry-failed";

const ACTION_PATHS = {
  pause: "/api/runs/{run_id}/pause",
  resume: "/api/runs/{run_id}/resume",
  stop: "/api/runs/{run_id}/stop",
  "retry-failed": "/api/runs/{run_id}/retry-failed",
} as const;

/** What the server allows from each state (DESIGN §6). */
export function availableActions(run: RunSummary): RunAction[] {
  const byStatus: Record<RunSummary["status"], RunAction[]> = {
    draft: ["resume", "stop"],
    running: ["pause", "stop"],
    waiting: ["resume", "pause", "stop"],
    paused: ["resume", "stop"],
    stopped: ["resume"],
    finished: [],
    finished_with_errors: [],
  };
  const actions = byStatus[run.status];
  return run.status !== "draft" && run.counts.failed > 0 ? [...actions, "retry-failed"] : actions;
}

type RunEvents = { summary: RunSummary; cells: { cells: CellView[] } };

/**
 * The row near where work is happening. Its cells carry about the newest `seq`
 * of the run, so the stream starting there replays little. (The API does not
 * say what the newest `seq` is.)
 */
export function frontierRow(run: RunSummary, rows: readonly number[]): number {
  const { total, done, skipped, failed, leased, cancelled } = run.counts;
  // Stopping stamps every cancelled cell, the last row last.
  if (cancelled > 0 || total === 0) return rows[rows.length - 1] ?? 0;
  const perRow = total / rows.length;
  const reached = Math.floor((done + skipped + failed + leased) / perRow);
  return rows[Math.min(rows.length - 1, Math.max(0, reached - 1))] ?? 0;
}

export function useRowIndex(runId: string, filter: Parameters<typeof rowsKey>[1]) {
  return useQuery({
    queryKey: rowsKey(runId, filter),
    queryFn: ({ signal }) => fetchRowIndex(runId, filter, signal),
    // The rows of a run never change; which of them match a filter does.
    staleTime: filter === "all" ? Infinity : 0,
    refetchOnWindowFocus: false,
  });
}

export function useRunLive(runId: string) {
  const queryClient = useQueryClient();
  const store = useMemo(
    () => new CellStore((from, to) => fetchCells(runId, from, to)),
    [runId],
  );
  const [since, setSince] = useState<number | null>(null);
  const summary = useQuery({
    queryKey: runKey(runId),
    queryFn: () => fetchRun(runId),
    // Once the stream is open it sends the summary every second.
    refetchInterval: since === null ? 2_000 : false,
  });
  const index = useRowIndex(runId, "all");
  const version = useSyncExternalStore(store.subscribe, store.getVersion);

  // The stream starts after the first load, from the newest change that load saw.
  useEffect(() => {
    if (since !== null || !summary.data || !index.data) return;
    let cancelled = false;
    const rows = index.data;
    const block = blockOf(frontierRow(summary.data, rows));
    const loaded = rows.length === 0 ? Promise.resolve() : store.load(block);
    void loaded.then(() => {
      if (cancelled) return;
      if (rows.length === 0 || store.isReady(block)) setSince(store.maxSeq());
    });
    return () => {
      cancelled = true;
    };
  }, [since, summary.data, index.data, store, version]);

  const stream: StreamStatus = useEventStream<RunEvents>(
    since === null ? null : `/api/runs/${encodeURIComponent(runId)}/events`,
    {
      summary: (run) => queryClient.setQueryData(runKey(runId), run),
      cells: (event) => store.apply(event.cells),
    },
    since,
  );

  // A run that is still being created grows.
  const total = summary.data?.counts.total;
  useEffect(() => {
    if (total !== undefined)
      void queryClient.invalidateQueries({ queryKey: rowsKey(runId, "all") });
  }, [total, runId, queryClient]);

  const mutation = useMutation({
    mutationFn: (action: RunAction) =>
      unwrap(api.POST(ACTION_PATHS[action], { params: { path: { run_id: runId } } })),
    onSuccess: (run) => queryClient.setQueryData(runKey(runId), run),
    // A refusal means the run changed under us: show what it is now.
    onError: () => void queryClient.invalidateQueries({ queryKey: runKey(runId) }),
  });
  const { mutate } = mutation;
  const act = useCallback((action: RunAction) => mutate(action), [mutate]);

  const [confirmingStop, setConfirmingStop] = useState(false);
  const [exporting, setExporting] = useState(false);

  return {
    store,
    summary: summary.data,
    summaryError: summary.error,
    refetchSummary: summary.refetch,
    /** True once blocks may be loaded: the stream then covers every later change. */
    ready: since !== null,
    stream,
    act,
    acting: mutation.isPending,
    actionError: mutation.error,
    confirmingStop,
    setConfirmingStop,
    exporting,
    setExporting,
  };
}

export type RunLive = ReturnType<typeof useRunLive>;
