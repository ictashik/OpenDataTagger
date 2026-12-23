import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { api, unwrap } from "@/api/client";
import { Page } from "@/components/page";
import { EmptyState, QueryState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { DataTable } from "@/components/table";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/input";
import { formatCount, percent } from "@/lib/format";
import { isActive, keys, useProjectScreen, type RunItem } from "./data";
import { StartRunDialog } from "./StartRunDialog";

const when = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "—";

/** Plain links: the session cookie signs the download. */
function Downloads({ run, provenance }: { run: RunItem; provenance: boolean }) {
  return (
    <span className="flex gap-2">
      {(["csv", "xlsx", "jsonl"] as const).map((format) => (
        <a
          key={format}
          href={`/api/runs/${run.id}/export?format=${format}&provenance=${provenance ? 1 : 0}`}
          download
          aria-label={`Download run ${run.number} as ${format.toUpperCase()}`}
          className="rounded underline underline-offset-2"
        >
          {format.toUpperCase()}
        </a>
      ))}
    </span>
  );
}

export default function RunsPage() {
  const { projectId = "" } = useParams();
  const project = useProjectScreen(projectId);
  const [starting, setStarting] = useState<"full" | "sample" | null>(null);
  const [provenance, setProvenance] = useState(false);
  const runs = useQuery({
    queryKey: keys.runs(projectId),
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/runs", {
          params: { path: { project_id: projectId } },
        }),
      ),
    refetchInterval: (query) =>
      query.state.data?.some((run) => isActive(run.status)) ? 2_000 : 15_000,
  });

  return (
    <Page
      title="Runs"
      actions={
        project.data && (
          <>
            <Button onClick={() => setStarting("sample")}>Run a sample…</Button>
            <Button variant="primary" onClick={() => setStarting("full")}>
              Start a run…
            </Button>
          </>
        )
      }
    >
      <QueryState
        query={runs}
        isEmpty={(list) => list.length === 0}
        empty={
          <EmptyState title="No runs yet">
            Try a sample of a few rows first: it shows what the answers look like.
          </EmptyState>
        }
      >
        {(list) => (
          <>
            <DataTable
              label="Runs"
              rows={[...list].reverse()}
              rowKey={(run) => run.id}
              columns={[
                {
                  id: "run",
                  header: "Run",
                  cell: (run) => (
                    <Link
                      to={`/runs/${run.id}`}
                      className="rounded font-semibold underline underline-offset-2"
                    >
                      run {run.number}
                    </Link>
                  ),
                },
                {
                  id: "status",
                  header: "State",
                  cell: (run) => (
                    <div className="grid justify-items-start gap-1">
                      <StatusBadge kind="run" status={run.status} />
                      {run.status === "waiting" && run.wait_reason && (
                        <span className="max-w-[40ch] font-sans text-attention">
                          {run.wait_reason}
                        </span>
                      )}
                    </div>
                  ),
                },
                {
                  id: "rows",
                  header: "Rows",
                  cell: (run) => {
                    if (!run.sample_rows) return "all";
                    const count = formatCount(run.sample_rows);
                    return run.sample_seed === null
                      ? `sample of ${count}`
                      : `random sample of ${count}, seed ${run.sample_seed}`;
                  },
                },
                // A run whose columns all make images names no chat model.
                { id: "models", header: "Models", cell: (run) => run.models.join(", ") || "—" },
                {
                  id: "done",
                  header: "Cells done",
                  numeric: true,
                  cell: ({ counts }) =>
                    `${formatCount(counts.done + counts.skipped)} of ${formatCount(counts.total)} (${percent(counts.done + counts.skipped, counts.total)}%)`,
                },
                {
                  id: "failed",
                  header: "Failed",
                  numeric: true,
                  cell: (run) => (
                    <span className={run.counts.failed ? "text-failed" : "text-muted"}>
                      {formatCount(run.counts.failed)}
                    </span>
                  ),
                },
                { id: "started", header: "Started", cell: (run) => when(run.started_at) },
                {
                  id: "export",
                  header: "Export",
                  cell: (run) => <Downloads run={run} provenance={provenance} />,
                },
              ]}
            />
            <label className="flex items-center gap-2">
              <Checkbox checked={provenance} onChange={(e) => setProvenance(e.target.checked)} />
              Include machine and model columns in exports
            </label>
          </>
        )}
      </QueryState>
      {project.data && (
        <StartRunDialog project={project.data} open={starting} onClose={() => setStarting(null)} />
      )}
    </Page>
  );
}
