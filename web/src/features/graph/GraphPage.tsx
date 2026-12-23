/**
 * The graph view of a project's columns (DESIGN §24): a second view of what the
 * list shows. A wire added or removed saves the column, which makes a version;
 * a node moved saves only where it is.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api, unwrap } from "@/api/client";
import { useKeyHints } from "@/components/shell-slots";
import { EmptyState, InlineError, QueryState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { keys, useProjectScreen } from "@/features/projects/data";
import GraphCanvas from "./GraphCanvas";
import { ViewSwitch } from "./ViewSwitch";
import { apply, describe, inverse, type Change, type Graph } from "./wires";

const HINTS = [
  { keys: "⌫", label: "remove the selected wire" },
  { keys: "←↑↓→", label: "move the selected column" },
];

interface Saved {
  text: string;
  /** What puts it back; empty once that has been done. */
  undo: Change[];
}

function Graphed({ projectId }: { projectId: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const key = [...keys.project(projectId), "graph"];
  const graph = useQuery({
    queryKey: key,
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/graph", {
          params: { path: { project_id: projectId } },
        }),
      ),
  });
  const [saved, setSaved] = useState<Saved | null>(null);

  // The list's editor copies a column into its form when it opens, and keeps that
  // copy: it must never open on columns cached from before a wire changed.
  const forgetColumns = () =>
    queryClient.removeQueries({ queryKey: keys.columns(projectId), type: "inactive" });

  const wireKey = ["graph-wire", projectId];
  const save = useMutation({
    mutationKey: wireKey,
    // One at a time: a second wire is computed on top of the first.
    scope: { id: `graph-wire-${projectId}` },
    mutationFn: ({ columnId, body }: Change) =>
      unwrap(
        api.PATCH("/api/columns/{column_id}", {
          params: { path: { column_id: columnId } },
          body,
        }),
      ),
    onError: () => setSaved(null),
    onSettled: () => {
      forgetColumns();
      // While another change is on its way, a fetch would show it undone.
      if (queryClient.isMutating({ mutationKey: wireKey }) === 1) {
        return queryClient.invalidateQueries({ queryKey: keys.project(projectId) });
      }
    },
  });

  const change = async (changes: Change[], undoing = false) => {
    await queryClient.cancelQueries({ queryKey: key });
    let next = queryClient.getQueryData<Graph>(key);
    if (!next || changes.length === 0) return;
    const said: string[] = [];
    const undo: Change[] = [];
    for (const one of changes) {
      said.push(describe(next, one));
      undo.push(inverse(next, one));
      next = apply(next, one);
    }
    queryClient.setQueryData(key, next);
    forgetColumns();
    setSaved({ text: said.join(" "), undo: undoing ? [] : undo });
    for (const one of changes) save.mutate(one);
  };

  const move = useMutation({
    scope: { id: `graph-move-${projectId}` },
    mutationFn: ({ columnId, x, y }: { columnId: string; x: number; y: number }) =>
      api.PUT("/api/columns/{column_id}/position", {
        params: { path: { column_id: columnId } },
        body: { x, y },
      }),
    onError: () => queryClient.invalidateQueries({ queryKey: key }),
  });

  const onMove = (columnId: string, x: number, y: number) => {
    queryClient.setQueryData<Graph>(
      key,
      (old) =>
        old && {
          ...old,
          columns: old.columns.map((c) =>
            c.id === columnId ? { ...c, x, y, placed: "saved" as const } : c,
          ),
        },
    );
    move.mutate({ columnId, x, y });
  };

  return (
    <>
      <p role="status" className="flex min-h-6 flex-wrap items-center gap-2">
        {saved &&
          (save.isPending ? "Saving…" : `${saved.text} Saved as a new version.`)}
        {saved && !save.isPending && saved.undo.length > 0 && (
          <Button size="sm" onClick={() => void change(saved.undo, true)}>
            Undo
          </Button>
        )}
      </p>
      <InlineError error={save.error} />
      <InlineError error={move.error} />
      <QueryState query={graph}>
        {(found) =>
          found.columns.length === 0 ? (
            <EmptyState title="No columns yet">
              <Link to={`/projects/${projectId}/columns?column=new`} className="underline">
                Add the first one
              </Link>
              , then wire it here.
            </EmptyState>
          ) : (
            <div className="odt-graph min-h-[320px] flex-1 overflow-hidden rounded-md border border-line">
              <GraphCanvas
                graph={found}
                projectId={projectId}
                onChange={(changes) => void change(changes)}
                onMove={onMove}
                onOpen={(id) => void navigate(`/projects/${projectId}/columns?column=${id}`)}
              />
            </div>
          )
        }
      </QueryState>
    </>
  );
}

export default function GraphPage() {
  const { projectId = "" } = useParams();
  useProjectScreen(projectId);
  useKeyHints(HINTS);
  return (
    <div className="flex h-full min-h-0 flex-col gap-2 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="mr-auto font-sans text-lg font-semibold">Columns</h1>
        <ViewSwitch projectId={projectId} />
        <Button asChild>
          <Link to={`/projects/${projectId}/columns?column=new`}>+ Add a column</Link>
        </Button>
      </div>
      <p className="max-w-[120ch] text-muted">
        Solid wire: context. Dashed: condition. Drag from a dot to another to add a wire; select one
        and press Delete to remove it. Click a column to edit it. The list view does all of this from
        the keyboard.
      </p>
      <Graphed key={projectId} projectId={projectId} />
    </div>
  );
}
