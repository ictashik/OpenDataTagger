import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api, unwrap } from "@/api/client";
import { Page } from "@/components/page";
import { EmptyState, InlineError, QueryState } from "@/components/states";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/table";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Checkbox } from "@/components/ui/input";
import { formatCount } from "@/lib/format";
import { keys, uploadDataset, useProjectScreen, type Project } from "./data";
import { FileDrop } from "./FileDrop";

const PAGE = 50;

/** Which input columns a prompt sees when a column does not choose its own. */
function ContextColumns({ project }: { project: Project }) {
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationFn: (context_columns: string[] | null) =>
      unwrap(
        api.PATCH("/api/projects/{project_id}", {
          params: { path: { project_id: project.id } },
          body: { context_columns },
        }),
      ),
    onSuccess: (saved) => queryClient.setQueryData(keys.project(project.id), saved),
  });
  const all = project.dataset?.columns ?? [];
  const chosen = new Set(project.context_columns ?? all);
  const toggle = (name: string, on: boolean) => {
    const next = all.filter((column) => (column === name ? on : chosen.has(column)));
    save.mutate(next.length === all.length ? null : next);
  };
  return (
    <fieldset className="grid gap-1" disabled={save.isPending}>
      <legend className="font-semibold">Columns the model sees by default</legend>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {all.map((name) => (
          <label key={name} className="flex items-center gap-1.5">
            <Checkbox checked={chosen.has(name)} onChange={(e) => toggle(name, e.target.checked)} />
            {name}
          </label>
        ))}
      </div>
      <InlineError error={save.error} />
    </fieldset>
  );
}

function Rows({ project }: { project: Project }) {
  const [offset, setOffset] = useState(0);
  const rows = useQuery({
    queryKey: [...keys.rows(project.id, offset), project.dataset?.id],
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/rows", {
          params: { path: { project_id: project.id }, query: { offset, limit: PAGE } },
        }),
      ),
    placeholderData: keepPreviousData,
  });
  return (
    <QueryState query={rows}>
      {(data) => (
        <div className="grid gap-2">
          <div className="rounded border border-line">
            <Table aria-label="Data rows">
              <THead>
                <Tr>
                  <Th numeric>#</Th>
                  {data.columns.map((column) => (
                    <Th key={column}>{column}</Th>
                  ))}
                </Tr>
              </THead>
              <TBody>
                {data.rows.map((row) => (
                  <Tr key={row.idx}>
                    <Td numeric className="text-muted">
                      {row.idx + 1}
                    </Td>
                    {data.columns.map((column) => (
                      <Td key={column}>
                        <div className="line-clamp-2 max-w-[48ch] min-w-16 break-words">
                          {row.data[column]}
                        </div>
                      </Td>
                    ))}
                  </Tr>
                ))}
              </TBody>
            </Table>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-muted tabular-nums">
              Rows {formatCount(data.offset + 1)}–{formatCount(data.offset + data.rows.length)} of{" "}
              {formatCount(data.total)}
            </span>
            <Button size="sm" disabled={offset === 0} onClick={() => setOffset(offset - PAGE)}>
              Previous
            </Button>
            <Button
              size="sm"
              disabled={offset + PAGE >= data.total}
              onClick={() => setOffset(offset + PAGE)}
            >
              Next
            </Button>
          </div>
        </div>
      )}
    </QueryState>
  );
}

function Manage({ project }: { project: Project }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [replacing, setReplacing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const upload = useMutation({
    mutationFn: (file: File) => uploadDataset(project.id, file),
    onSuccess: () => setReplacing(false),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.project(project.id) }),
  });
  const remove = useMutation({
    mutationFn: () =>
      api.DELETE("/api/projects/{project_id}", { params: { path: { project_id: project.id } } }),
    onSuccess: async () => {
      queryClient.removeQueries({ queryKey: keys.project(project.id) });
      await queryClient.invalidateQueries({ queryKey: keys.projects });
      void navigate("/projects");
    },
  });
  return (
    <>
      <Button onClick={() => setReplacing(true)}>Replace data…</Button>
      <Button variant="danger" onClick={() => setDeleting(true)}>
        Delete project…
      </Button>
      <Dialog open={replacing} onOpenChange={setReplacing}>
        <DialogContent
          title="Replace the data"
          description="Later runs use the new file. Earlier runs keep the rows they ran on."
        >
          <FileDrop onFile={(file) => upload.mutate(file)} disabled={upload.isPending}>
            {upload.isPending ? "Uploading…" : "Drop the new file here"}
          </FileDrop>
          <InlineError error={upload.error} />
        </DialogContent>
      </Dialog>
      <Dialog open={deleting} onOpenChange={setDeleting}>
        <DialogContent
          title={`Delete ${project.name}?`}
          description="Its data, columns, runs and answers are deleted. This cannot be undone."
        >
          <InlineError error={remove.error} />
          <div className="flex justify-end gap-2">
            <Button onClick={() => setDeleting(false)}>Keep it</Button>
            <Button variant="danger" disabled={remove.isPending} onClick={() => remove.mutate()}>
              Delete project
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}

export default function DataPage() {
  const { projectId = "" } = useParams();
  const project = useProjectScreen(projectId);
  const queryClient = useQueryClient();
  const upload = useMutation({
    mutationFn: (file: File) => uploadDataset(projectId, file),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.project(projectId) }),
  });
  return (
    <Page
      title="Data"
      actions={
        project.data && (
          <>
            <Manage project={project.data} />
            {project.data.dataset && (
              <Button asChild variant="primary">
                <Link to={`/projects/${projectId}/columns`}>Output columns →</Link>
              </Button>
            )}
          </>
        )
      }
    >
      <QueryState query={project}>
        {(p) =>
          p.dataset ? (
            <>
              <p className="text-muted">
                {p.dataset.filename} · {formatCount(p.dataset.row_count)} rows ·{" "}
                {p.dataset.columns.length} columns
              </p>
              <ContextColumns project={p} />
              <Rows key={p.dataset.id} project={p} />
            </>
          ) : (
            <>
              <EmptyState title="This project has no data yet" />
              <FileDrop onFile={(file) => upload.mutate(file)} disabled={upload.isPending}>
                {upload.isPending ? "Uploading…" : "Drop a data file here"}
              </FileDrop>
              <InlineError error={upload.error} />
            </>
          )
        }
      </QueryState>
    </Page>
  );
}
