/** Gold labelling (DESIGN §13, §21): the right answers a model is measured against. */
import { useQuery } from "@tanstack/react-query";
import { Link, useParams, useSearchParams } from "react-router";
import { Page } from "@/components/page";
import { EmptyState, QueryState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { isImageSpec } from "@/features/images/spec";
import { useProjectScreen } from "@/features/projects/data";
import { ColumnPicker } from "./ColumnPicker";
import { columnsQuery } from "./data";
import { Labeller } from "./Labeller";
import { NeedsSetup } from "./NeedsSetup";

export default function GoldPage() {
  const { projectId = "" } = useParams();
  const project = useProjectScreen(projectId);
  const columns = useQuery(columnsQuery(projectId));
  const [params, setParams] = useSearchParams();
  const asked = params.get("column");
  const all = (columns.data ?? []).filter((c) => !c.archived);
  // A picture has no right answer to write down.
  const active = all.filter((c) => !isImageSpec(c.spec));
  const column = active.find((c) => c.id === asked) ?? active[0];

  return (
    <Page
      title="Gold"
      actions={
        column && (
          <Button asChild>
            <Link to={`/projects/${projectId}/arena?column=${column.id}`}>Compare models</Link>
          </Button>
        )
      }
    >
      <p className="max-w-[80ch] font-sans text-muted">
        Label some rows yourself, without seeing what any model says. The Arena then measures each
        model against them.
      </p>
      <QueryState query={project}>
        {(p) => (
          <QueryState query={columns}>
            {() =>
              !column && all.length > 0 && p.dataset ? (
                <EmptyState title="Pictures are not labelled">
                  They have no right answer.{" "}
                  <Link to={`/projects/${p.id}/arena`} className="underline">
                    Compare image models in the Arena
                  </Link>
                  .
                </EmptyState>
              ) : !column || !p.dataset ? (
                <NeedsSetup projectId={p.id} hasData={!!p.dataset} />
              ) : (
                <>
                  <ColumnPicker
                    columns={active}
                    value={column.id}
                    onChange={(id) => setParams({ column: id }, { replace: true })}
                  />
                  <Labeller key={`${column.id}-${p.dataset.id}`} project={p} column={column} />
                </>
              )
            }
          </QueryState>
        )}
      </QueryState>
    </Page>
  );
}
