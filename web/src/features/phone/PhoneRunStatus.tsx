import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { api, unwrap, type components } from "@/api/client";
import { useEventStream } from "@/api/sse";
import { Page } from "@/components/page";
import { ProgressBar } from "@/components/progress-bar";
import { InlineError, QueryState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { CutOffNotice } from "@/features/run/CutOffNotice";
import { formatCount, formatDuration, percent } from "@/lib/format";

type Summary = components["schemas"]["RunSummary"];
type Action = "pause" | "resume" | "stop" | "retry-failed";

/**
 * Past every change the run can have, so the stream sends summaries only and
 * no cells: a phone has no grid.
 */
const NO_CELLS = Number.MAX_SAFE_INTEGER;

function send(action: Action, run_id: string) {
  const options = { params: { path: { run_id } } };
  if (action === "pause") return unwrap(api.POST("/api/runs/{run_id}/pause", options));
  if (action === "resume") return unwrap(api.POST("/api/runs/{run_id}/resume", options));
  if (action === "stop") return unwrap(api.POST("/api/runs/{run_id}/stop", options));
  return unwrap(api.POST("/api/runs/{run_id}/retry-failed", options));
}

function Line({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="flex justify-between gap-3 border-t border-line py-2.5">
      <dt className="text-muted">{label}</dt>
      <dd className={`tabular-nums ${tone ?? ""}`}>{value}</dd>
    </div>
  );
}

function Controls({ run }: { run: Summary }) {
  const queryClient = useQueryClient();
  const [stopping, setStopping] = useState(false);
  const act = useMutation({
    mutationFn: (action: Action) => send(action, run.id),
    onSuccess: (summary) => queryClient.setQueryData(["runs", run.id, "phone"], summary),
  });
  const canPause = run.status === "running" || run.status === "waiting";
  const canResume = ["paused", "stopped", "draft"].includes(run.status);
  const canStop = ["running", "waiting", "paused", "draft"].includes(run.status);
  const canRetry = run.counts.failed > 0 && run.status !== "draft";
  const button = (action: Action, label: string, variant?: "primary" | "default") => (
    <Button size="lg" variant={variant} disabled={act.isPending} onClick={() => act.mutate(action)}>
      {label}
    </Button>
  );
  return (
    <div className="grid gap-2.5">
      {canPause && button("pause", "Pause")}
      {canResume && button("resume", "Resume", "primary")}
      {canRetry && button("retry-failed", `Retry ${formatCount(run.counts.failed)} failed`)}
      {canStop &&
        (stopping ? (
          <div role="group" aria-label="Stop this run?" className="grid gap-2.5">
            <p>Stop this run? Cells not yet answered are cancelled. You can resume later.</p>
            <Button
              size="lg"
              variant="danger"
              disabled={act.isPending}
              onClick={() => {
                setStopping(false);
                act.mutate("stop");
              }}
            >
              Yes, stop it
            </Button>
            <Button size="lg" onClick={() => setStopping(false)}>
              Keep going
            </Button>
          </div>
        ) : (
          <Button size="lg" variant="danger" onClick={() => setStopping(true)}>
            Stop
          </Button>
        ))}
      <InlineError error={act.error} />
    </div>
  );
}

function Status({ run }: { run: Summary }) {
  const { counts } = run;
  const finished = counts.done + counts.skipped;
  const working = run.machines.filter((machine) => machine.state === "working").length;
  return (
    <div className="grid gap-3">
      <p className="flex items-center justify-between gap-2">
        <span className="min-w-0 truncate font-semibold">
          {run.project_name} · run {run.number}
        </span>
        <StatusBadge kind="run" status={run.status} />
      </p>
      <p className="font-mono text-6xl font-semibold tracking-tighter tabular-nums">
        {percent(finished, counts.total)}%
      </p>
      <ProgressBar
        label="Cells done"
        total={counts.total}
        segments={[
          { value: finished, tone: "ok" },
          { value: counts.failed, tone: "failed" },
        ]}
        className="h-2"
      />
      {run.status === "waiting" && (
        <div role="alert" className="grid gap-1 rounded-[10px] border border-attention p-3">
          <p className="break-words text-attention">{run.wait_reason ?? "Waiting."}</p>
          <p>
            It carries on by itself once it may start and a machine can take the work. To trust,
            resume or add a machine, or to change its hours, open Fleet on a computer.
          </p>
        </div>
      )}
      <CutOffNotice columns={run.cut_off} className="rounded-[10px] border border-attention p-3" />
      <dl>
        <Line label="Done" value={`${formatCount(finished)} of ${formatCount(counts.total)} cells`} />
        <Line
          label="Time left"
          value={run.status === "running" ? formatDuration(run.eta_seconds) : "—"}
        />
        <Line label="Machines working" value={String(working)} />
        <Line
          label="Failed"
          value={formatCount(counts.failed)}
          tone={counts.failed ? "text-failed" : undefined}
        />
        {counts.blocked > 0 && (
          <Line label="Blocked by a failure" value={formatCount(counts.blocked)} />
        )}
        {run.needs_review > 0 && (
          <Line label="To review" value={formatCount(run.needs_review)} tone="text-attention" />
        )}
      </dl>
      <Controls run={run} />
    </div>
  );
}

export default function PhoneRunStatus() {
  const { runId = "" } = useParams();
  const queryClient = useQueryClient();
  const run = useQuery({
    queryKey: ["runs", runId, "phone"],
    queryFn: () => unwrap(api.GET("/api/runs/{run_id}", { params: { path: { run_id: runId } } })),
    // The stream brings the changes; this covers a connection that drops it.
    refetchInterval: 15_000,
  });
  const stream = useEventStream<{ summary: Summary }>(
    run.data ? `/api/runs/${encodeURIComponent(runId)}/events` : null,
    { summary: (summary) => queryClient.setQueryData(["runs", runId, "phone"], summary) },
    NO_CELLS,
  );
  return (
    <Page title="Run status">
      <Link to="/runs" className="justify-self-start rounded underline underline-offset-2">
        ← All runs
      </Link>
      {run.data && stream === "retrying" && (
        <p role="status" className="text-muted">
          Reconnecting. These numbers may be old.
        </p>
      )}
      <QueryState query={run}>{(data) => <Status key={data.id} run={data} />}</QueryState>
    </Page>
  );
}
