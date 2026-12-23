/**
 * The labelling session: the server's queue of unlabelled rows, the rows seen
 * in this session (to step back to), and saving. Only GETs load rows (I5).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, unwrap } from "@/api/client";
import { goldKeys, goldQuery, saveLabels, type QueueRow } from "./data";

/** Rows fetched at a time, on top of the ones skipped; the server allows 500. */
const PAGE = 30;
const MOST = 500;

export function useLabelling(projectId: string, columnId: string) {
  const queryClient = useQueryClient();
  const [plan, setPlan] = useState({ round: 0, limit: PAGE });
  /** Rows passed in this session, oldest first. */
  const [seen, setSeen] = useState<QueueRow[]>([]);
  const [skipped, setSkipped] = useState<ReadonlySet<number>>(new Set());
  /** Position in `seen` when stepping back; null at the next new row. */
  const [cursor, setCursor] = useState<number | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const gold = useQuery(goldQuery(projectId, columnId));
  const queue = useQuery({
    queryKey: goldKeys.queue(projectId, columnId, plan.round),
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/gold/queue", {
          params: {
            path: { project_id: projectId },
            query: { column_id: columnId, limit: plan.limit },
          },
        }),
      ),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    // A later visit starts from the server's queue, not from this cache.
    gcTime: 0,
  });

  const passed = new Set(seen.map((item) => item.row));
  const fresh = queue.data?.rows.find((item) => !passed.has(item.row)) ?? null;
  const current = cursor === null ? fresh : (seen[cursor] ?? null);

  const restart = () => {
    setSeen([]);
    setSkipped(new Set());
    setCursor(null);
    setPlan(({ round }) => ({ round: round + 1, limit: PAGE }));
  };

  /** Past the current row; `left` is how many rows stay skipped. */
  const forward = (left: number) => {
    if (!current) return;
    if (cursor !== null) {
      setCursor(cursor + 1 < seen.length ? cursor + 1 : null);
      return;
    }
    setSeen((list) => [...list, current]);
    // The last row of a full page: ask for more, past the skipped ones.
    const rows = queue.data?.rows ?? [];
    const another = rows.some((item) => item.row !== current.row && !passed.has(item.row));
    if (!another && rows.length === plan.limit && left < MOST) {
      setPlan({ round: plan.round + 1, limit: Math.min(MOST, left + PAGE) });
    }
  };

  const save = useMutation({
    mutationFn: (input: { row: number; value: string | null; datasetId: string }) =>
      saveLabels(projectId, columnId, [{ row: input.row, value: input.value }]),
    onSuccess: async (changes, input) => {
      if (changes.dataset_id !== input.datasetId) {
        // The data was replaced under us: the label went onto a row never shown.
        if (input.value !== null) {
          await saveLabels(projectId, columnId, [{ row: input.row, value: null }]);
        }
        setProblem("The project's data was replaced while you were labelling. Start again.");
        restart();
      } else if (changes.rejected_count > 0) {
        setProblem(`Not saved: ${changes.rejected[0]?.reason ?? "the label was refused"}`);
        return;
      } else if (input.value !== null) {
        const still = new Set([...skipped].filter((row) => row !== input.row));
        setSkipped(still);
        forward(still.size);
      }
      await queryClient.invalidateQueries({ queryKey: goldKeys.gold(projectId, columnId) });
    },
  });

  const clear = () => {
    setProblem(null);
    save.reset();
  };

  return {
    gold,
    queue,
    current,
    /** The current row's label, a person's or an agent's. */
    label: gold.data?.labels.find((l) => l.row === current?.row) ?? null,
    saving: save.isPending,
    error: save.error,
    problem,
    skipped: skipped.size,
    finished: !!queue.data && !current,
    canBack: cursor === null ? seen.length > 0 : cursor > 0,
    revisiting: cursor !== null,
    answer(value: string) {
      if (!current || !queue.data || save.isPending) return;
      clear();
      save.mutate({ row: current.row, value, datasetId: queue.data.dataset_id });
    },
    remove() {
      if (!current || !queue.data || save.isPending) return;
      clear();
      save.mutate({ row: current.row, value: null, datasetId: queue.data.dataset_id });
    },
    next() {
      if (!current || save.isPending) return;
      clear();
      const left = cursor === null ? new Set([...skipped, current.row]) : skipped;
      setSkipped(left);
      forward(left.size);
    },
    back() {
      if (save.isPending) return;
      clear();
      const target = cursor === null ? seen.length - 1 : cursor - 1;
      if (target >= 0) setCursor(target);
    },
    /** Shows one labelled row, to change or remove its label. */
    async open(row: number) {
      if (save.isPending) return;
      clear();
      const found = seen.findIndex((item) => item.row === row);
      if (found >= 0) return setCursor(found);
      if (current?.row === row) return;
      try {
        const page = await unwrap(
          api.GET("/api/projects/{project_id}/rows", {
            params: { path: { project_id: projectId }, query: { offset: row, limit: 1 } },
          }),
        );
        const data = page.rows[0]?.data;
        if (!data) return setProblem(`Row ${row + 1} is not in the current data.`);
        setSeen((list) => [...list, { row, data }]);
        setCursor(seen.length);
      } catch (error) {
        setProblem(error instanceof Error ? error.message : String(error));
      }
    },
    restart() {
      clear();
      restart();
    },
  };
}
