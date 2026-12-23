/** The queue of answers to accept, edit or reject (DESIGN §13). */
import { useQuery } from "@tanstack/react-query";
import { Link, useParams, useSearchParams } from "react-router";
import { api, unwrap } from "@/api/client";
import { useShellProject } from "@/components/shell-slots";
import { EmptyState, QueryState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/input";
import { projectQuery } from "@/features/run/grid/queries";
import { defaultMode, MODES, type ReviewMode } from "./queue";
import { ReviewQueue } from "./ReviewQueue";

export default function ReviewPage() {
  const { projectId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const project = useQuery(projectQuery(projectId));
  const runs = useQuery({
    queryKey: ["cockpit", "runs", projectId],
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/runs", {
          params: { path: { project_id: projectId } },
        }),
      ),
  });
  useShellProject({ id: projectId, name: project.data?.name });

  const newest = runs.data?.reduce<(typeof runs.data)[number] | undefined>(
    (best, run) => (!best || run.number > best.number ? run : best),
    undefined,
  );
  const run = runs.data?.find((r) => r.id === params.get("run")) ?? newest;
  const asked = MODES.find((mode) => mode.id === params.get("show"))?.id;
  const mode: ReviewMode | undefined = run && (asked ?? defaultMode(run));
  const show = (next: { run?: string; show?: string }) =>
    setParams({ ...(run && { run: run.id }), ...(mode && { show: mode }), ...next }, {
      replace: true,
    });

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-3 px-4 py-2">
        <h1 className="mr-auto font-sans text-lg font-semibold">Review</h1>
        {run && mode && runs.data && (
          <>
            <StatusBadge kind="run" status={run.status} />
            <label className="flex items-center gap-1.5 text-muted">
              Run
              <Select
                value={run.id}
                onChange={(event) => show({ run: event.target.value })}
                className="w-auto"
              >
                {runs.data.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.number}
                    {r.sample_rows ? ` (sample of ${r.sample_rows})` : ""}
                  </option>
                ))}
              </Select>
            </label>
            <label className="flex items-center gap-1.5 text-muted">
              Show
              <Select
                value={mode}
                onChange={(event) => show({ show: event.target.value })}
                className="w-auto"
              >
                {MODES.map(({ id, label }) => (
                  <option key={id} value={id}>
                    {label}
                  </option>
                ))}
              </Select>
            </label>
            <Button asChild size="sm">
              <Link to={`/runs/${run.id}`}>Open the grid</Link>
            </Button>
          </>
        )}
      </div>
      <QueryState
        query={runs}
        isEmpty={(list) => list.length === 0}
        empty={
          <EmptyState
            title="No runs yet"
            action={
              <Button asChild>
                <Link to={`/projects/${projectId}/runs`}>Go to runs</Link>
              </Button>
            }
          >
            Start a run, then come back to check its answers.
          </EmptyState>
        }
      >
        {() =>
          // The queue is rebuilt when the run or what is shown changes.
          run &&
          mode && (
            <ReviewQueue
              key={`${run.id}:${mode}`}
              run={run}
              mode={mode}
              onCheckAll={() => show({ show: "all" })}
            />
          )
        }
      </QueryState>
    </div>
  );
}
