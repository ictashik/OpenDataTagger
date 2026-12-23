/**
 * A new comparison of image models (v1's compare screen, DESIGN §21): the same
 * rows of one image column, a picture per model, nothing scored. The column is
 * not edited: each contender names the model its run uses.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, unwrap } from "@/api/client";
import { InlineError, QueryState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Checkbox, Input, Select } from "@/components/ui/input";
import { arenaKeys } from "@/features/arena/data";
import { ColumnPicker } from "@/features/gold/ColumnPicker";
import type { Column } from "@/features/gold/data";
import { keys, type Host, type Project } from "@/features/projects/data";
import { knownModels } from "@/features/projects/machines";
import { formatCount } from "@/lib/format";
import { imageOptionsQuery, type ImageOptions } from "./data";
import { draftFrom } from "./settings";

/** As v1: more pictures side by side cannot be read. */
export const MOST_MODELS = 6;
/** Rows to start with: a picture can take minutes. */
const ROWS = "3";

interface Graph {
  columns: {
    name: string;
    image: boolean;
    context: string[];
    condition: { field: string } | null;
  }[];
}

/** The earlier columns a run fills before this one, as the server resolved them. */
function readBy(graph: Graph, name: string): Graph["columns"] {
  const at = graph.columns.findIndex((c) => c.name === name);
  const wanted = new Set([at]);
  for (let i = at; i >= 0; i--) {
    if (!wanted.has(i)) continue;
    const column = graph.columns[i];
    for (const read of [...column.context, column.condition?.field]) {
      const source = graph.columns.findIndex((c, index) => index < i && c.name === read);
      if (source >= 0) wanted.add(source);
    }
  }
  return graph.columns.filter((_, index) => index !== at && wanted.has(index));
}

const counted = (n: number, noun: string) => `${formatCount(n)} ${noun}${n === 1 ? "" : "s"}`;

function Form({
  project,
  columns,
  column,
  onColumn,
  hosts,
  options,
  graph,
}: {
  project: Project;
  columns: Column[];
  column: Column;
  onColumn: (columnId: string) => void;
  hosts: Host[];
  options: ImageOptions;
  graph: Graph;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const own = draftFrom(column.spec.extra).model;
  const checked = Boolean((column.spec.extra["image"] as { check?: unknown } | undefined)?.check);
  const ids = options.models.map((model) => model.id);
  const [picked, setPicked] = useState<string[] | null>(null);
  // The column's own model and one other, to start with.
  const models =
    picked ?? [...ids.filter((id) => id === own), ...ids.filter((id) => id !== own)].slice(0, 2);

  const [typed, setTyped] = useState(ROWS);
  const total = project.dataset?.row_count ?? 0;
  const wanted = Number(typed);
  const rowsValid = typed.trim() !== "" && Number.isInteger(wanted) && wanted >= 1;
  const rows = rowsValid ? Math.min(wanted, total) : 0;

  const reads = readBy(graph, column.name)
    .filter((c) => !c.image)
    .map((c) => c.name);
  const chatModels = knownModels(hosts, project.allowed_machines);
  const [chosen, setChosen] = useState("");
  const chat = chatModels.includes(chosen) ? chosen : (chatModels[0] ?? "");

  const start = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/projects/{project_id}/arenas", {
          params: { path: { project_id: project.id } },
          body: {
            column_id: column.id,
            contenders: models.map((model) => ({
              image_model: model,
              models: reads.length > 0 ? [chat] : [],
            })),
            rows: wanted,
          },
        }),
      ),
    onSuccess: async (report) => {
      queryClient.setQueryData(arenaKeys.one(report.id), report);
      await queryClient.invalidateQueries({ queryKey: arenaKeys.list(project.id) });
      void navigate(`/projects/${project.id}/arena/${report.id}`);
    },
  });

  const ready = models.length > 0 && rowsValid && (reads.length === 0 || chat !== "");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (ready && !start.isPending) start.mutate();
  };

  return (
    <form
      onSubmit={submit}
      noValidate
      aria-label="New comparison"
      className="grid max-w-3xl gap-3 rounded-lg border border-line bg-panel p-3"
    >
      <h2 className="font-sans font-semibold">New comparison</h2>
      <ColumnPicker columns={columns} value={column.id} onChange={onColumn} />

      <fieldset className="grid gap-1">
        <legend className="mb-1 font-semibold">Image models to compare (up to {MOST_MODELS})</legend>
        {options.errors.map((failure) => (
          <p key={failure.host} className="break-words text-attention">
            The image server {failure.host} could not be asked: {failure.detail}
          </p>
        ))}
        {options.models.length === 0 && (
          <p className="text-attention">
            No image model is downloaded on an image server.{" "}
            <Link to="/fleet" className="underline">
              Open Fleet
            </Link>
            .
          </p>
        )}
        {options.models.map((model) => (
          <div key={model.id} className="flex flex-wrap items-baseline gap-x-2">
            <label className="flex items-center gap-2">
              <Checkbox
                checked={models.includes(model.id)}
                disabled={!models.includes(model.id) && models.length >= MOST_MODELS}
                onChange={(e) => {
                  start.reset();
                  setPicked(
                    e.target.checked ? [...models, model.id] : models.filter((m) => m !== model.id),
                  );
                }}
              />
              {model.label}
            </label>
            <span className="text-muted">
              on {model.hosts.join(", ")}
              {model.id === own && " · the column’s model"}
            </span>
          </div>
        ))}
      </fieldset>

      <label className="flex items-center gap-2">
        Compare on the first picked
        <Input
          type="number"
          min={1}
          aria-label="Rows to compare"
          aria-invalid={!rowsValid || undefined}
          className="w-20"
          value={typed}
          onChange={(e) => {
            start.reset();
            setTyped(e.target.value);
          }}
        />
        rows
      </label>

      {reads.length > 0 && (
        <div className="max-w-sm">
          <Field
            label="Chat model for the columns it reads"
            hint={`${reads.join(", ")}: each contender fills them again.`}
            error={chat === "" && "No chat model is known. Add a host in Fleet."}
          >
            {(control) => (
              <Select {...control} value={chat} onChange={(e) => setChosen(e.target.value)}>
                {chatModels.map((tag) => (
                  <option key={tag}>{tag}</option>
                ))}
              </Select>
            )}
          </Field>
        </div>
      )}

      <p className="text-muted">
        One picture per model and row, with this column’s own size, steps, guidance, seed and
        add-ons. Nothing is scored, and the column is not changed.
        {checked && " The column’s picture check is not run."}
      </p>

      <InlineError error={start.error} />
      <div className="flex flex-wrap items-center justify-end gap-2">
        {ready && (
          <span className="mr-auto text-muted tabular-nums">
            {counted(models.length, "model")} on {counted(rows, "row")}:{" "}
            {counted(models.length * rows, "picture")}
          </span>
        )}
        <Button type="submit" variant="primary" disabled={!ready || start.isPending}>
          {start.isPending ? "Starting…" : "Start the comparison"}
        </Button>
      </div>
    </form>
  );
}

export function NewImageArena(props: {
  project: Project;
  columns: Column[];
  column: Column;
  onColumn: (columnId: string) => void;
  hosts: Host[];
}) {
  const options = useQuery({ ...imageOptionsQuery, refetchOnMount: "always" });
  const graph = useQuery({
    queryKey: [...keys.project(props.project.id), "graph"],
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/graph", {
          params: { path: { project_id: props.project.id } },
        }),
      ),
    refetchOnMount: "always",
  });
  return (
    <QueryState query={options}>
      {(found) => (
        <QueryState query={graph}>
          {(wires) => <Form {...props} options={found} graph={wires} />}
        </QueryState>
      )}
    </QueryState>
  );
}
