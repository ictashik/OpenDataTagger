import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api, unwrap, type components } from "@/api/client";
import { Page } from "@/components/page";
import { ProgressBar } from "@/components/progress-bar";
import { EmptyState, QueryState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { formatCount, formatDuration, percent } from "@/lib/format";

type Run = components["schemas"]["StatusRun"];

const ACTIVE = ["running", "waiting", "draft", "paused"];

/** Going runs first; among equals, the ones that need a person. */
function order(a: Run, b: Run): number {
  const rank = (run: Run) => (ACTIVE.includes(run.status) ? 0 : 2) + (run.attention ? 0 : 1);
  return rank(a) - rank(b);
}

function RunCard({ run }: { run: Run }) {
  const { counts } = run;
  const finished = counts.done + counts.skipped;
  return (
    <li>
      <Link
        to={`/runs/${run.id}`}
        className="grid gap-2 rounded-[10px] border border-line bg-panel p-3"
      >
        <span className="flex items-center gap-2">
          <span className="mr-auto min-w-0 truncate font-semibold">
            {run.project_name} · run {run.number}
          </span>
          <StatusBadge kind="run" status={run.status} />
        </span>
        <span className="flex items-baseline justify-between gap-2 tabular-nums">
          <span className="font-mono text-2xl font-semibold">
            {percent(finished, counts.total)}%
          </span>
          <span className="text-muted">
            {formatCount(finished)} of {formatCount(counts.total)}
            {run.status === "running" && run.eta_seconds !== null
              ? ` · ${formatDuration(run.eta_seconds)} left`
              : ""}
          </span>
        </span>
        <ProgressBar
          label={`${run.project_name} run ${run.number}`}
          total={counts.total}
          segments={[
            { value: finished, tone: "ok" },
            { value: counts.failed, tone: "failed" },
          ]}
        />
        {(counts.failed > 0 || run.needs_review > 0) && (
          <span className="flex gap-3">
            {counts.failed > 0 && (
              <span className="text-failed">{formatCount(counts.failed)} failed</span>
            )}
            {run.needs_review > 0 && (
              <span className="text-attention">{formatCount(run.needs_review)} to review</span>
            )}
          </span>
        )}
        {run.status === "waiting" && run.wait_reason && (
          <span className="break-words text-attention">{run.wait_reason}</span>
        )}
      </Link>
    </li>
  );
}

export default function PhoneRunList() {
  const status = useQuery({
    queryKey: ["status"],
    queryFn: () => unwrap(api.GET("/api/status")),
    refetchInterval: 3_000,
  });
  return (
    <Page title="Runs">
      <QueryState
        query={status}
        isEmpty={(data) => data.runs.length === 0}
        empty={<EmptyState title="No runs yet">Start one on a computer.</EmptyState>}
      >
        {(data) => (
          <>
            {!data.engine_running && data.runs.some((run) => ACTIVE.includes(run.status)) && (
              <p role="alert" className="text-attention">
                The engine is not running, so nothing is being worked on. Start the server on the
                computer again.
              </p>
            )}
            <ul aria-label="Runs" className="grid gap-3">
              {[...data.runs].sort(order).map((run) => (
                <RunCard key={run.id} run={run} />
              ))}
            </ul>
          </>
        )}
      </QueryState>
    </Page>
  );
}
