import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, unwrap } from "@/api/client";
import { Page } from "@/components/page";
import { ProgressBar } from "@/components/progress-bar";
import { EmptyState, QueryState } from "@/components/states";
import { statusInfo } from "@/components/status";
import { StatusBadge } from "@/components/status-badge";
import { DataTable } from "@/components/table";
import { Input } from "@/components/ui/input";
import { formatCompact, formatCount, formatDuration, percent } from "@/lib/format";
import { keys, type Project, type StatusRun, type Usage } from "./data";
import { NewProject } from "./NewProject";

const LIVE_MS = 2_000;
/** Token totals move slowly, and the server has more to add up for them. */
const USAGE_MS = 30_000;

/** The order of the states: what is going first, what is over last. */
const RANK: Record<string, number> = {
  running: 0,
  waiting: 1,
  draft: 2,
  paused: 3,
  finished_with_errors: 4,
  stopped: 5,
  finished: 6,
};
const NEVER_RUN = 7;
/** States after these keep the order the projects came in. */
const LAST_PINNED = 3;

interface Entry {
  project: Project;
  /** The run the row is about: one that is going, else the newest. */
  run: Project["latest_run"] | StatusRun;
  /** Its counts, when /api/status knows it. */
  live: StatusRun | undefined;
  rank: number;
  /** Tokens over all its runs; undefined when no call reported any. */
  usage: Usage | undefined;
}

/** A sample can finish while an older run of the project is still going. */
function entry(project: Project, runs: StatusRun[], totals: Usage[]): Entry {
  const mine = runs.filter((r) => r.project_id === project.id);
  const live =
    mine.find((r) => r.status === "running") ??
    mine.find((r) => r.status === "waiting") ??
    runs.find((r) => r.id === project.latest_run?.id);
  // /api/status is polled more cheaply and more often than the project list.
  const run = live ?? project.latest_run;
  const usage = totals.find((u) => u.project_id === project.id);
  return { project, run, live, usage, rank: run ? (RANK[run.status] ?? NEVER_RUN) : NEVER_RUN };
}

/** Short to compare; the exact count on hover. */
function Tokens({ count }: { count: number | null | undefined }) {
  if (count === null || count === undefined) return <span className="text-muted">—</span>;
  return <span title={`${formatCount(count)} tokens`}>{formatCompact(count)}</span>;
}

const pinned = ({ rank }: Entry) => Math.min(rank, LAST_PINNED + 1);

/** By project name, or by how the state of its run begins. */
function matches({ project, run }: Entry, wanted: string): boolean {
  const state = run ? statusInfo("run", run.status).label : "never run";
  return project.name.toLowerCase().includes(wanted) || state.startsWith(wanted);
}

function RunCell({ project, run, live }: Entry) {
  if (!run) return <span className="text-muted">never run</span>;
  const over = run.status === "finished" || run.status === "finished_with_errors";
  const counts = live?.counts;
  const answered = counts ? counts.done + counts.skipped : 0;
  return (
    <div className="grid gap-1">
      <span className="flex flex-wrap items-center gap-2">
        <Link to={`/runs/${run.id}`} className="rounded underline underline-offset-2">
          run {run.number}
        </Link>
        <StatusBadge kind="run" status={run.status} />
        {counts && !over && (
          <span className="tabular-nums text-muted">
            {formatCount(answered)} of {formatCount(counts.total)} ({percent(answered, counts.total)}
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
      {counts && !over && (
        <ProgressBar
          label={`${project.name} run ${run.number}`}
          total={counts.total}
          segments={[
            { value: answered, tone: "ok" },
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

/** Every project, those with a run going on top, until a column is sorted by. */
function ProjectTable({
  projects,
  runs,
  totals,
}: {
  projects: Project[];
  runs: StatusRun[];
  totals: Usage[];
}) {
  const [search, setSearch] = useState("");
  const wanted = search.trim().toLowerCase();
  const rows = projects
    .map((project) => entry(project, runs, totals))
    .filter((row) => !wanted || matches(row, wanted))
    .sort((a, b) => pinned(a) - pinned(b));
  return (
    <>
      <Input
        type="search"
        aria-label="Search projects"
        placeholder="Search by name or state"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        className="max-w-80"
      />
      <DataTable
        label="Projects"
        rows={rows}
        rowKey={({ project }) => project.id}
        empty={<p className="text-muted">No project matches “{search.trim()}”.</p>}
        columns={[
          {
            id: "name",
            header: "Project",
            sortValue: ({ project }) => project.name,
            cell: ({ project }) => (
              <Link
                to={`/projects/${project.id}/data`}
                className="rounded font-semibold underline underline-offset-2"
              >
                {project.name}
              </Link>
            ),
          },
          {
            id: "rows",
            header: "Rows",
            numeric: true,
            sortValue: ({ project }) => project.dataset?.row_count,
            cell: ({ project }) =>
              project.dataset ? formatCount(project.dataset.row_count) : "—",
          },
          {
            id: "outputs",
            header: "Outputs",
            numeric: true,
            sortValue: ({ project }) => project.column_count,
            cell: ({ project }) => project.column_count,
          },
          {
            id: "tokens-in",
            header: "Tokens in",
            numeric: true,
            sortValue: ({ usage }) => usage?.prompt_tokens,
            cell: ({ usage }) => <Tokens count={usage?.prompt_tokens} />,
          },
          {
            id: "tokens-out",
            header: "Tokens out",
            numeric: true,
            sortValue: ({ usage }) => usage?.completion_tokens,
            cell: ({ usage }) => <Tokens count={usage?.completion_tokens} />,
          },
          {
            id: "run",
            header: "Run",
            sortValue: ({ rank }) => rank,
            cell: (row) => <RunCell {...row} />,
          },
        ]}
      />
    </>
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

  const usage = useQuery({
    queryKey: keys.usage,
    queryFn: () => unwrap(api.GET("/api/projects/usage")),
    refetchInterval: USAGE_MS,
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
          <ProjectTable
            projects={list}
            runs={status.data?.runs ?? []}
            totals={usage.data ?? []}
          />
        )}
      </QueryState>
    </Page>
  );
}
