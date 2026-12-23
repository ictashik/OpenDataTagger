/**
 * Keeps one run screen current: the summary, the cells in view, one event
 * stream, and the actions on the run.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { api, unwrap, type components } from "@/api/client";
import { useEventStream, type StreamStatus } from "@/api/sse";
import { Activity } from "./activity";
import { CellStore } from "./cellStore";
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

type RunEvents = { summary: RunSummary; cells: components["schemas"]["CellsEvent"] };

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
  // Where the run is working and how fast, from the same cells the store is given.
  const [store, activity] = useMemo(() => {
    const activity = new Activity();
    const load = async (from: number, to: number) => {
      const cells = await fetchCells(runId, from, to);
      activity.note(cells, false);
      return cells;
    };
    return [new CellStore(load), activity] as const;
  }, [runId]);
  const [since, setSince] = useState<number | null>(null);
  const summary = useQuery({
    queryKey: runKey(runId),
    queryFn: () => fetchRun(runId),
    // Once the stream is open it sends the summary every second.
    refetchInterval: since === null ? 2_000 : false,
  });
  useSyncExternalStore(store.subscribe, store.getVersion);

  // The stream starts at the newest change the first summary knew of. Cells are
  // loaded only after that, so every later change reaches the screen.
  if (since === null && summary.data) setSince(summary.data.last_seq);

  const stream: StreamStatus = useEventStream<RunEvents>(
    since === null ? null : `/api/runs/${encodeURIComponent(runId)}/events`,
    {
      summary: (run) => queryClient.setQueryData(runKey(runId), run),
      cells: (event) => {
        activity.note(event.cells, true); // first: the rows drawn next read it
        store.apply(event.cells);
      },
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
    activity,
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
