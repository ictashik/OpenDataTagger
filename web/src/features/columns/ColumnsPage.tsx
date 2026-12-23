import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { api, unwrap } from "@/api/client";
import { Page } from "@/components/page";
import { useKeyHints } from "@/components/shell-slots";
import { EmptyState, InlineError, QueryState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { ViewSwitch } from "@/features/graph/ViewSwitch";
import { isImageSpec } from "@/features/images/spec";
import { keys, useProjectScreen, type Project } from "@/features/projects/data";
import { StartRunDialog } from "@/features/projects/StartRunDialog";
import { ColumnPanels } from "@/shell/ColumnPanels";
import { ResizeSeparator, usePanelWidth } from "@/shell/ResizeSeparator";
import { ColumnEditor } from "./ColumnEditor";
import { ColumnList } from "./ColumnList";
import { optionsSource } from "@/features/references/lookup";
import { draftFrom, EMPTY_DRAFT, toSpec, type Column, type Draft } from "./form";
import { ImportConfig } from "./ImportConfig";
import { PreviewPane } from "./PreviewPane";

const NEW = "new";
const HINTS = [{ keys: "⌘↵", label: "save column" }];

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/**
 * `saved` for every field the person has not changed since `before`. Options a
 * panel saved replace typed ones: a list column has its own or the files' (§23).
 */
function caughtUp(draft: Draft, before: Draft, saved: Draft): Draft {
  const next = { ...saved };
  const replaced = before.options !== saved.options;
  for (const key of Object.keys(draft) as (keyof Draft)[]) {
    if (key === "options" && replaced) continue;
    if (!same(draft[key], before[key])) Object.assign(next, { [key]: draft[key] });
  }
  return next;
}

/** The editor of one column, or of a new one. Remounted when the choice changes. */
function Editing({
  project,
  columns,
  column,
  onDirty,
  onSaved,
  onCancelNew,
  onRemove,
  onSample,
}: {
  project: Project;
  columns: Column[];
  column: Column | null;
  onDirty: (dirty: boolean) => void;
  onSaved: (saved: Column) => void;
  onCancelNew: () => void;
  onRemove: (column: Column) => void;
  onSample: () => void;
}) {
  const saved = column ? draftFrom(column.spec) : EMPTY_DRAFT;
  const [draft, setDraft] = useState<Draft>(saved);
  const [tried, setTried] = useState(false);
  // A panel under the editor may save the column too (images changes its type,
  // references its options): the editor's copy follows.
  const [before, setBefore] = useState(saved);
  if (!same(before, saved)) {
    setBefore(saved);
    setDraft(caughtUp(draft, before, saved));
  }
  const queryClient = useQueryClient();
  const dirty = !same(draft, saved);
  const optionsFrom = column ? optionsSource(column.spec.extra) : "";
  const { errors } = toSpec(draft, optionsFrom !== "");

  const save = useMutation({
    mutationFn: (spec: NonNullable<ReturnType<typeof toSpec>["spec"]>) =>
      unwrap(
        column
          ? api.PATCH("/api/columns/{column_id}", {
              params: { path: { column_id: column.id } },
              body: spec,
            })
          : api.POST("/api/projects/{project_id}/columns", {
              params: { path: { project_id: project.id } },
              body: { ...spec, extra: {} },
            }),
      ),
    onSuccess: async (result) => {
      queryClient.setQueryData<Column[]>(keys.columns(project.id), (list = []) =>
        list.some((c) => c.id === result.id)
          ? list.map((c) => (c.id === result.id ? result : c))
          : [...list, result],
      );
      setDraft(draftFrom(result.spec));
      setTried(false);
      onDirty(false);
      onSaved(result);
      await queryClient.invalidateQueries({ queryKey: keys.project(project.id) });
    },
  });

  const change = (next: Draft) => {
    save.reset();
    setDraft(next);
    onDirty(JSON.stringify(next) !== JSON.stringify(saved));
  };
  const submit = () => {
    setTried(true);
    const { spec } = toSpec(draft, optionsFrom !== "");
    if (spec && !save.isPending && (dirty || !column)) save.mutate(spec);
  };

  const position = column ? columns.findIndex((c) => c.id === column.id) : columns.length;
  const names = columns.map((c) => c.name);
  const version = [
    project.updated_at,
    project.dataset?.id,
    ...columns.map((c) => c.version_id),
  ].join(",");

  return (
    <>
      <section aria-label="Editor" className="min-w-0">
        <ColumnEditor
          draft={draft}
          onChange={change}
          errors={tried ? errors : {}}
          inputs={project.dataset?.columns ?? []}
          earlier={names.slice(0, position)}
          later={names.slice(position + 1)}
          projectContext={project.context_columns}
          dirty={dirty}
          saving={save.isPending}
          saveError={save.error}
          isNew={!column}
          image={isImageSpec(column?.spec)}
          optionsFrom={optionsFrom}
          onSave={submit}
          onRevert={() => {
            change(saved);
            setTried(false);
            if (!column) onCancelNew();
          }}
          extraActions={
            column && (
              <>
                <Button variant="ghost" onClick={() => onRemove(column)}>
                  Remove…
                </Button>
                <Button
                  onClick={onSample}
                  disabled={dirty || !project.dataset}
                  title={dirty ? "Save first" : undefined}
                >
                  Run a sample…
                </Button>
              </>
            )
          }
        />
        {column && <ColumnPanels projectId={project.id} column={column} />}
      </section>
      <section aria-label="Preview" className="min-w-0 xl:sticky xl:top-0 xl:self-start">
        <h2 className="mb-2 font-sans font-semibold">Exact messages</h2>
        {column && project.dataset ? (
          <PreviewPane
            projectId={project.id}
            columnId={column.id}
            rowCount={project.dataset.row_count}
            version={version}
            stale={dirty}
          />
        ) : (
          <p className="text-muted">
            {project.dataset
              ? "Save the column to see what would be sent for any row."
              : "Add data to the project to see what would be sent."}
          </p>
        )}
      </section>
    </>
  );
}

function Workspace({ project, columns }: { project: Project; columns: Column[] }) {
  const queryClient = useQueryClient();
  const listWidth = usePanelWidth("columns", { min: 160, max: 480, initial: 208 });
  const [params, setParams] = useSearchParams();
  const asked = params.get("column");
  const column = columns.find((c) => c.id === asked) ?? (asked === NEW ? null : columns[0]) ?? null;
  const selected = column?.id ?? (asked === NEW || columns.length === 0 ? NEW : null);

  const [dirty, setDirty] = useState(false);
  const [leaving, setLeaving] = useState<string | null>(null);
  const [removing, setRemoving] = useState<Column | null>(null);
  const [removed, setRemoved] = useState<Column | null>(null);
  const [sampling, setSampling] = useState(false);
  // Bumped to drop a new column's draft.
  const [drafts, setDrafts] = useState(0);
  // Name the column in the URL, so that reordering does not change the choice.
  useEffect(() => {
    if (!asked && column) setParams({ column: column.id }, { replace: true });
  }, [asked, column, setParams]);

  const show = (id: string | null) => {
    setDirty(false);
    setDrafts((n) => n + 1);
    setParams(id ? { column: id } : {}, { replace: true });
  };
  const select = (id: string) => {
    if (id === selected) return;
    if (dirty) setLeaving(id);
    else show(id);
  };

  const refresh = () => queryClient.invalidateQueries({ queryKey: keys.project(project.id) });

  const move = useMutation({
    mutationFn: ({ id, position }: { id: string; position: number }) =>
      api.PATCH("/api/columns/{column_id}", {
        params: { path: { column_id: id } },
        body: { position },
      }),
    onMutate: ({ id, position }) => {
      queryClient.setQueryData<Column[]>(keys.columns(project.id), (list = []) => {
        const next = list.filter((c) => c.id !== id);
        const moved = list.find((c) => c.id === id);
        if (moved) next.splice(position, 0, moved);
        return next;
      });
    },
    onSettled: refresh,
  });

  const archive = useMutation({
    mutationFn: ({ column, archived }: { column: Column; archived: boolean }) =>
      api.PATCH("/api/columns/{column_id}", {
        params: { path: { column_id: column.id } },
        body: archived ? { archived } : { archived, position: column.position },
      }),
    onSuccess: async (_, { column, archived }) => {
      setRemoving(null);
      setRemoved(archived ? column : null);
      await refresh();
      show(archived ? null : column.id);
    },
  });

  return (
    <>
      <InlineError error={move.error} />
      {removed && (
        <p role="status" className="flex items-center gap-2">
          Removed “{removed.name}” from later runs.
          <Button
            size="sm"
            disabled={archive.isPending}
            onClick={() => archive.mutate({ column: removed, archived: false })}
          >
            Undo
          </Button>
          <InlineError error={archive.error} />
        </p>
      )}
      <div
        className="relative grid items-start gap-4 lg:grid-cols-[var(--odt-panel-columns)_minmax(0,1fr)] xl:grid-cols-[var(--odt-panel-columns)_minmax(0,1fr)_minmax(0,1fr)]"
        style={listWidth.style}
      >
        <nav aria-label="Columns" className="grid grid-cols-1 gap-2 lg:row-span-2 xl:row-span-1">
          <ColumnList
            columns={columns}
            selected={selected}
            onSelect={select}
            onMove={(id, position) => move.mutate({ id, position })}
          />
          <Button onClick={() => select(NEW)} aria-current={selected === NEW || undefined}>
            + Add a column
          </Button>
          {columns.length > 1 && (
            <p className="text-muted">Answered top to bottom. Later columns can use earlier ones.</p>
          )}
        </nav>
        <ResizeSeparator
          label="Column list"
          panel={listWidth}
          side="left"
          gap={16}
          className="hidden lg:block"
        />
        <Editing
          key={column?.id ?? `${NEW}-${drafts}`}
          project={project}
          columns={columns}
          column={column}
          onDirty={setDirty}
          onSaved={(result) => {
            if (result.id !== asked) setParams({ column: result.id }, { replace: true });
          }}
          onCancelNew={() => show(null)}
          onRemove={setRemoving}
          onSample={() => setSampling(true)}
        />
      </div>

      <Dialog open={leaving !== null} onOpenChange={(open) => !open && setLeaving(null)}>
        <DialogContent
          title="Discard unsaved changes?"
          description="The changes to this column have not been saved."
        >
          <div className="flex justify-end gap-2">
            <Button onClick={() => setLeaving(null)}>Keep editing</Button>
            <Button
              variant="danger"
              onClick={() => {
                show(leaving);
                setLeaving(null);
              }}
            >
              Discard
            </Button>
          </div>
        </DialogContent>
      </Dialog>
      <Dialog open={removing !== null} onOpenChange={(open) => !open && setRemoving(null)}>
        <DialogContent
          title={`Remove ${removing?.name}?`}
          description="Later runs leave it out. Earlier runs keep their answers."
        >
          <InlineError error={archive.error} />
          <div className="flex justify-end gap-2">
            <Button onClick={() => setRemoving(null)}>Keep it</Button>
            <Button
              variant="danger"
              disabled={archive.isPending}
              onClick={() => removing && archive.mutate({ column: removing, archived: true })}
            >
              Remove column
            </Button>
          </div>
        </DialogContent>
      </Dialog>
      <StartRunDialog
        project={project}
        open={sampling ? "sample" : null}
        onClose={() => setSampling(false)}
      />
    </>
  );
}

export default function ColumnsPage() {
  const { projectId = "" } = useParams();
  const project = useProjectScreen(projectId);
  useKeyHints(HINTS);
  const columns = useQuery({
    queryKey: keys.columns(projectId),
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/columns", {
          params: { path: { project_id: projectId } },
        }),
      ),
  });
  return (
    <Page title="Columns" actions={<ViewSwitch projectId={projectId} />}>
      <QueryState query={project}>
        {(p) => (
          <QueryState query={columns}>
            {(list) => (
              <>
                {!p.dataset && (
                  <EmptyState title="This project has no data yet" className="p-3">
                    <Link to={`/projects/${p.id}/data`} className="underline">
                      Add a data file
                    </Link>{" "}
                    so prompts can use its columns.
                  </EmptyState>
                )}
                <ImportConfig projectId={p.id} />
                <Workspace project={p} columns={list} />
              </>
            )}
          </QueryState>
        )}
      </QueryState>
    </Page>
  );
}
