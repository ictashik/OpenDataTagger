/**
 * The files a column looks things up in (§23): attach them, watch them being
 * indexed, remove them. The engine indexes; this screen only reads.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";
import { api, unwrap } from "@/api/client";
import { Page } from "@/components/page";
import { ProgressBar } from "@/components/progress-bar";
import { EmptyState, InlineError, QueryState } from "@/components/states";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/table";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { keys, useProjectScreen } from "@/features/projects/data";
import { formatCount } from "@/lib/format";
import {
  referencesKey,
  referencesQuery,
  sizeInWords,
  uploadReference,
  vectorModels,
  type Reference,
  type References,
} from "./data";

function Index({ file }: { file: Reference }) {
  if (file.status === "ready") {
    return <span className="text-accent">Ready · {formatCount(file.passages)} passages</span>;
  }
  if (file.status === "failed") {
    return (
      <span className="break-words text-failed">
        ✕ Failed: {file.error} Add the file again to retry.
      </span>
    );
  }
  return (
    <div className="grid min-w-40 gap-1">
      <span>
        Indexing {formatCount(file.indexed)} of {formatCount(file.passages)} passages
      </span>
      <ProgressBar
        label={`Index of ${file.filename}`}
        total={file.passages}
        segments={[{ value: file.indexed, tone: "working" }]}
      />
      {file.error && <span className="break-words text-attention">Last try: {file.error}</span>}
    </div>
  );
}

function Files({ data, onRemove }: { data: References; onRemove: (file: Reference) => void }) {
  if (data.files.length === 0) {
    return (
      <EmptyState title="No reference files yet">
        A code list, a guideline or notes: a column set to look things up sends the closest passages
        of these files with each row.
      </EmptyState>
    );
  }
  return (
    <div className="rounded border border-line">
      <Table aria-label="Reference files">
        <THead>
          <Tr>
            <Th>File</Th>
            <Th numeric>Size</Th>
            <Th>Embedding model</Th>
            <Th>Index</Th>
            <Th>
              <span className="sr-only">Actions</span>
            </Th>
          </Tr>
        </THead>
        <TBody>
          {data.files.map((file) => (
            <Tr key={file.id}>
              <Td>
                <span className="break-all">{file.filename}</span>
              </Td>
              <Td numeric className="whitespace-nowrap text-muted">
                {sizeInWords(file.size_bytes)}
              </Td>
              <Td className="text-muted">{file.embedding_model}</Td>
              <Td>
                <Index file={file} />
              </Td>
              <Td>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`Remove ${file.filename}`}
                  onClick={() => onRemove(file)}
                >
                  Remove…
                </Button>
              </Td>
            </Tr>
          ))}
        </TBody>
      </Table>
    </div>
  );
}

function AddFile({ projectId, files }: { projectId: string; files: Reference[] }) {
  const queryClient = useQueryClient();
  const project = useProjectScreen(projectId);
  const hosts = useQuery({
    queryKey: keys.hosts,
    queryFn: () => unwrap(api.GET("/api/hosts")),
    refetchOnMount: "always",
  });
  const known = hosts.data
    ? vectorModels(hosts.data, project.data?.allowed_machines ?? null)
    : [];
  // A project has one embedding model.
  const fixed = files[0]?.embedding_model;
  const [typed, setTyped] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [missing, setMissing] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const list = useId();
  const model = fixed ?? typed.trim();

  const upload = useMutation({
    mutationFn: (chosen: File) => uploadReference(projectId, chosen, model),
    onSuccess: () => {
      // The emptied form is not one with something missing.
      setMissing(false);
      setFile(null);
      if (input.current) input.current.value = "";
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: referencesKey(projectId) }),
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setMissing(true);
    if (file && model && !upload.isPending) upload.mutate(file);
  };

  return (
    <form aria-label="Add a reference file" onSubmit={submit} className="grid max-w-xl gap-3">
      <h2 className="font-sans font-semibold">Add a file</h2>
      <Field
        label="Embedding model"
        error={missing && !model ? "Name the model that makes the vectors." : undefined}
        hint={
          fixed
            ? "A project has one. Remove its files to use another."
            : "An embedding model on an ollama machine this project allows, such as nomic-embed-text:latest."
        }
      >
        {(control) => (
          <>
            <Input
              {...control}
              list={list}
              value={fixed ?? typed}
              readOnly={fixed !== undefined}
              onChange={(e) => setTyped(e.target.value)}
            />
            <datalist id={list}>
              {known.map((tag) => (
                <option key={tag} value={tag} />
              ))}
            </datalist>
          </>
        )}
      </Field>
      <Field
        label="Reference file"
        error={missing && !file ? "Choose a file." : undefined}
        hint="CSV (one passage per row), PDF, TXT or MD, up to 50 MB. It stays on this server and is sent only to this project's machines."
      >
        {(control) => (
          <Input
            {...control}
            ref={input}
            type="file"
            accept=".csv,.pdf,.txt,.md"
            onChange={(e) => {
              upload.reset();
              setFile(e.target.files?.[0] ?? null);
            }}
          />
        )}
      </Field>
      <InlineError error={upload.error} />
      <div>
        <Button type="submit" variant="primary" disabled={upload.isPending}>
          {upload.isPending ? "Adding…" : "Add file"}
        </Button>
      </div>
    </form>
  );
}

export default function ReferencesPage() {
  const { projectId = "" } = useParams();
  useProjectScreen(projectId);
  const queryClient = useQueryClient();
  const references = useQuery(referencesQuery(projectId));
  const [removing, setRemoving] = useState<Reference | null>(null);
  const remove = useMutation({
    mutationFn: (id: string) =>
      api.DELETE("/api/references/{reference_id}", { params: { path: { reference_id: id } } }),
    onSuccess: () => setRemoving(null),
    onSettled: () => queryClient.invalidateQueries({ queryKey: referencesKey(projectId) }),
  });
  return (
    <Page
      title="References"
      actions={
        <Button asChild>
          <Link to={`/projects/${projectId}/columns`}>Output columns →</Link>
        </Button>
      }
    >
      <QueryState query={references}>
        {(data) => (
          <>
            {data.waiting && (
              <p role="status" className="break-words text-attention">
                Indexing is waiting: {data.waiting}
              </p>
            )}
            <Files data={data} onRemove={setRemoving} />
            <AddFile projectId={projectId} files={data.files} />
          </>
        )}
      </QueryState>
      <Dialog
        open={removing !== null}
        onOpenChange={(open) => {
          if (!open) setRemoving(null);
          remove.reset();
        }}
      >
        <DialogContent
          title={`Remove ${removing?.filename}?`}
          description="Later runs do not use it. A run that already started with it keeps it."
        >
          <InlineError error={remove.error} />
          <div className="flex justify-end gap-2">
            <Button onClick={() => setRemoving(null)}>Keep it</Button>
            <Button
              variant="danger"
              disabled={remove.isPending}
              onClick={() => removing && remove.mutate(removing.id)}
            >
              Remove file
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </Page>
  );
}
