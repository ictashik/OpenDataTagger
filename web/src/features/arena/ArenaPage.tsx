/** The Arena (DESIGN §13, §21): compare models on the same rows of one column. */
import { useQuery } from "@tanstack/react-query";
import { Link, useParams, useSearchParams } from "react-router";
import { api, unwrap } from "@/api/client";
import { Page } from "@/components/page";
import { EmptyState, QueryState } from "@/components/states";
import { DataTable } from "@/components/table";
import { Button } from "@/components/ui/button";
import { columnsQuery, goldQuery } from "@/features/gold/data";
import { NeedsSetup } from "@/features/gold/NeedsSetup";
import { NewImageArena } from "@/features/images/NewImageArena";
import { isImageSpec } from "@/features/images/spec";
import { keys, useProjectScreen, type Project } from "@/features/projects/data";
import { formatCount } from "@/lib/format";
import { arenasQuery } from "./data";
import { NewArena } from "./NewArena";

const when = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

function Earlier({ projectId }: { projectId: string }) {
  const arenas = useQuery({
    ...arenasQuery(projectId),
    refetchInterval: (query) => (query.state.data?.some((a) => !a.finished) ? 3_000 : false),
  });
  return (
    <section aria-label="Comparisons" className="grid gap-2">
      <h2 className="font-sans font-semibold">Comparisons</h2>
      <QueryState
        query={arenas}
        isEmpty={(list) => list.length === 0}
        empty={
          <EmptyState title="No comparisons yet">
            Start one above to see which model is right most often, and how long it takes.
          </EmptyState>
        }
      >
        {(list) => (
          <DataTable
            label="Comparisons"
            rows={list}
            rowKey={(arena) => arena.id}
            columns={[
              {
                id: "column",
                header: "Column",
                cell: (arena) => (
                  <Link
                    to={`/projects/${projectId}/arena/${arena.id}`}
                    className="rounded font-semibold underline underline-offset-2"
                  >
                    {arena.column}
                  </Link>
                ),
              },
              {
                id: "models",
                header: "Models",
                cell: (arena) => arena.contenders.map((c) => c.label).join(", "),
              },
              {
                id: "rows",
                header: "Rows",
                numeric: true,
                cell: (arena) => formatCount(arena.rows),
              },
              {
                id: "kind",
                header: "Scored",
                cell: (arena) =>
                  arena.comparison ? (
                    <span className="text-muted">no gold</span>
                  ) : arena.human_gold > 0 ? (
                    "accuracy"
                  ) : (
                    <span className="text-attention">agreement with an agent</span>
                  ),
              },
              {
                id: "state",
                header: "State",
                cell: (arena) =>
                  arena.finished ? (
                    <span className="text-accent">✓ finished</span>
                  ) : arena.contenders.some((c) => c.status === "waiting") ? (
                    <span className="text-attention">! waiting</span>
                  ) : (
                    <span className="text-muted">○ not finished</span>
                  ),
              },
              { id: "created", header: "Started", cell: (arena) => when(arena.created_at) },
            ]}
          />
        )}
      </QueryState>
    </section>
  );
}

function Setup({ project }: { project: Project }) {
  const [params, setParams] = useSearchParams();
  const columns = useQuery(columnsQuery(project.id));
  const hosts = useQuery({
    queryKey: keys.hosts,
    queryFn: () => unwrap(api.GET("/api/hosts")),
    refetchOnMount: "always",
  });
  const active = (columns.data ?? []).filter((c) => !c.archived);
  const column = active.find((c) => c.id === params.get("column")) ?? active[0];
  // Pictures have no gold: their form compares image models.
  const pictures = column !== undefined && isImageSpec(column.spec);
  const gold = useQuery({
    ...goldQuery(project.id, column?.id ?? ""),
    enabled: !!column && !!project.dataset && !pictures,
    refetchOnMount: "always",
  });
  const choose = (id: string) => setParams({ column: id }, { replace: true });

  return (
    <QueryState query={columns}>
      {() =>
        !column || !project.dataset ? (
          <NeedsSetup projectId={project.id} hasData={!!project.dataset} />
        ) : (
          <QueryState query={hosts}>
            {(list) => pictures ? (
              <NewImageArena
                key={column.id}
                project={project}
                columns={active}
                column={column}
                onColumn={choose}
                hosts={list}
              />
            ) : (
              <QueryState query={gold}>
                {(found) => (
                  <NewArena
                    key={column.id}
                    project={project}
                    columns={active}
                    column={column}
                    onColumn={choose}
                    hosts={list}
                    gold={found}
                  />
                )}
              </QueryState>
            )}
          </QueryState>
        )
      }
    </QueryState>
  );
}

export default function ArenaPage() {
  const { projectId = "" } = useParams();
  const project = useProjectScreen(projectId);
  return (
    <Page
      title="Arena"
      actions={
        <Button asChild>
          <Link to={`/projects/${projectId}/gold`}>Label rows</Link>
        </Button>
      }
    >
      <QueryState query={project}>
        {(p) => (
          <>
            <Setup project={p} />
            <Earlier projectId={p.id} />
          </>
        )}
      </QueryState>
    </Page>
  );
}
