/**
 * "Try one row": a sample run of the first row, watched here, with how long it
 * took and what that means for the whole data. The run fills every column of
 * that row, as any run does.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, unwrap } from "@/api/client";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import type { Column } from "@/features/columns/form";
import { keys, type Project } from "@/features/projects/data";
import { StartRunDialog } from "@/features/projects/StartRunDialog";
import { formatCount, formatDuration } from "@/lib/format";
import { imageKeys } from "./data";
import { Picture } from "./Picture";
import { isImageSpec } from "./spec";

const OVER = ["finished", "finished_with_errors", "stopped"];
const POLL_MS = 1_000;

function Result({ project, columnId, runId }: { project: Project; columnId: string; runId: string }) {
  const run = useQuery({
    queryKey: [...imageKeys.run(runId), "summary"],
    queryFn: () => unwrap(api.GET("/api/runs/{run_id}", { params: { path: { run_id: runId } } })),
    refetchInterval: (query) =>
      query.state.data && OVER.includes(query.state.data.status) ? false : POLL_MS,
  });
  const status = run.data?.status;
  const over = status !== undefined && OVER.includes(status);
  // Keyed by the run's state, so that its end is read once more.
  const cells = useQuery({
    queryKey: [...imageKeys.run(runId), "cells", status],
    queryFn: () => unwrap(api.GET("/api/images", { params: { query: { run_id: runId } } })),
    refetchInterval: over ? false : POLL_MS,
    placeholderData: (previous) => previous,
  });
  const item = cells.data?.items.find((i) => i.column_id === columnId);
  const made = item?.images.filter((image) => image.current) ?? [];
  const open = (
    <Link to={`/runs/${runId}`} className="underline">
      Open the run
    </Link>
  );

  if (run.isError || cells.isError) return <InlineError error={run.error ?? cells.error} />;
  if (item?.status === "failed")
    return (
      <p role="status" className="break-words text-failed">
        ✕ No picture: {item.error ?? "the image server failed"}. {open}
      </p>
    );
  if (item?.status === "done" && made.length > 0) {
    const seconds = made[0].elapsed_ms / 1000;
    const rows = project.dataset?.row_count ?? 0;
    return (
      <div className="grid gap-1.5">
        <ul aria-label="Pictures of row 1" className="flex flex-wrap gap-2">
          {made.map((image, index) => (
            <li key={image.id}>
              <Picture
                src={image.url}
                alt={`Picture ${index + 1} of row 1`}
                className="max-h-56 max-w-full rounded-md border border-line"
              />
            </li>
          ))}
        </ul>
        <p role="status">
          Row 1 took {seconds < 10 ? `${seconds.toFixed(1)} s` : formatDuration(seconds)} on{" "}
          {made[0].machine}. All {formatCount(rows)} rows of this column: about{" "}
          {formatDuration(seconds * rows)} on one machine. {open}
        </p>
      </div>
    );
  }
  return (
    <p role="status" className="text-muted">
      {over
        ? "No picture was made for row 1: the column was skipped, or a column before it failed. "
        : status === "waiting"
          ? `Waiting: ${run.data?.wait_reason ?? "no machine is free"}. `
          : status === "paused"
            ? "The run is paused. "
            : "Making the picture of row 1… "}
      {open}
    </p>
  );
}

export function TryRow({
  project,
  columns,
  column,
  disabled,
}: {
  project: Project;
  columns: Column[];
  column: Column;
  /** Unsaved settings, or none yet. */
  disabled: boolean;
}) {
  const queryClient = useQueryClient();
  const [runId, setRunId] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const onlyImages = columns.every((c) => isImageSpec(c.spec));
  const start = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/projects/{project_id}/runs", {
          params: { path: { project_id: project.id } },
          body: { models: [], sample_rows: 1, priority: 0 },
        }),
      ),
    onSuccess: (run) => {
      setRunId(run.id);
      void queryClient.invalidateQueries({ queryKey: keys.project(project.id) });
    },
  });

  return (
    <div className="grid justify-items-start gap-2">
      <Button
        disabled={disabled || !project.dataset || start.isPending}
        onClick={() => (onlyImages ? start.mutate() : setAsking(true))}
      >
        {onlyImages ? "Try row 1" : "Try row 1…"}
      </Button>
      <p className="text-muted">
        {!project.dataset
          ? "Add data to the project first."
          : "A sample run of the first row: it fills every column of that row and shows the time it takes."}
      </p>
      <InlineError error={start.error} />
      {runId && <Result key={runId} project={project} columnId={column.id} runId={runId} />}
      {!onlyImages && (
        <StartRunDialog
          project={project}
          open={asking ? "sample" : null}
          sampleRows={1}
          onStarted={setRunId}
          onClose={() => setAsking(false)}
        />
      )}
    </div>
  );
}
