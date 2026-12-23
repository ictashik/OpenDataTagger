import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api, unwrap } from "@/api/client";
import { Page } from "@/components/page";
import { ProgressBar } from "@/components/progress-bar";
import { EmptyState, QueryState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { DataTable } from "@/components/table";
import { formatCount, formatDuration, percent } from "@/lib/format";
import { keys, type Project, type StatusRun } from "./data";
import { NewProject } from "./NewProject";

const LIVE_MS = 2_000;

function RunCell({ project, live }: { project: Project; live: StatusRun | undefined }) {
  // /api/status is polled more cheaply and more often than the project list.
  const run = live ?? project.latest_run;
  if (!run) return <span className="text-muted">never run</span>;
  const counts = live?.counts;
  const finished = counts ? counts.done + counts.skipped : 0;
  return (
    <div className="grid gap-1">
      <span className="flex flex-wrap items-center gap-2">
        <Link to={`/runs/${run.id}`} className="rounded underline underline-offset-2">
          run {run.number}
        </Link>
        <StatusBadge kind="run" status={run.status} />
        {counts && (
          <span className="tabular-nums text-muted">
            {formatCount(finished)} of {formatCount(counts.total)} ({percent(finished, counts.total)}
            %)
          </span>
        )}
        {!!counts?.failed && (
          <span className="text-failed">{formatCount(counts.failed)} failed</span>
        )}
        {live?.status === "running" && live.eta_seconds !== null && (
          <span className="text-muted">{formatDuration(live.eta_seconds)} left</span>
        )}
      </span>
      {counts && (
        <ProgressBar
          label={`${project.name} run ${run.number}`}
          total={counts.total}
          segments={[
            { value: finished, tone: "ok" },
            { value: counts.failed, tone: "failed" },
          ]}
          className="max-w-80"
        />
      )}
      {run.status === "waiting" && run.wait_reason && (
        <p className="max-w-[60ch] whitespace-normal font-sans text-attention">{run.wait_reason}</p>
      )}
    </div>
  );
}

export default function ProjectsPage() {
  const projects = useQuery({
    queryKey: keys.projects,
    queryFn: () => unwrap(api.GET("/api/projects")),
    refetchInterval: 4 * LIVE_MS,
  });
  const status = useQuery({
    queryKey: keys.status,
    queryFn: () => unwrap(api.GET("/api/status")),
    refetchInterval: LIVE_MS,
  });

  return (
    <Page title="Projects">
      <NewProject />
      <QueryState
        query={projects}
        isEmpty={(list) => list.length === 0}
        empty={
          <EmptyState title="No projects yet">
            Drop a data file above. Then add the columns you want a model to fill in.
          </EmptyState>
        }
      >
        {(list) => (
          <DataTable
            label="Projects"
            rows={list}
            rowKey={(p) => p.id}
            columns={[
              {
                id: "name",
                header: "Project",
                cell: (p) => (
                  <Link
                    to={`/projects/${p.id}/data`}
                    className="rounded font-semibold underline underline-offset-2"
                  >
                    {p.name}
                  </Link>
                ),
              },
              {
                id: "rows",
                header: "Rows",
                numeric: true,
                cell: (p) => (p.dataset ? formatCount(p.dataset.row_count) : "—"),
              },
              { id: "outputs", header: "Outputs", numeric: true, cell: (p) => p.column_count },
              {
                id: "run",
                header: "Latest run",
                cell: (p) => (
                  <RunCell
                    project={p}
                    live={status.data?.runs.find((r) => r.id === p.latest_run?.id)}
                  />
                ),
              },
            ]}
          />
        )}
      </QueryState>
    </Page>
  );
}
