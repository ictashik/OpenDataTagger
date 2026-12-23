/** Labels from the reviews of a run, or from a column of the data (DESIGN §21). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { api, unwrap } from "@/api/client";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Select } from "@/components/ui/input";
import { keys, type Project } from "@/features/projects/data";
import { formatCount } from "@/lib/format";
import { goldKeys, type Changes, type Column } from "./data";

/** Rejected labels listed on screen; the count is always the full one. */
const LISTED = 5;

function Result({ changes }: { changes: Changes }) {
  if (changes.stored + changes.skipped + changes.kept_human + changes.rejected_count === 0) {
    return (
      <p role="status" className="text-attention">
        Nothing to take: no answer there has been accepted or edited.
      </p>
    );
  }
  const parts = [
    `${formatCount(changes.stored)} labels stored`,
    changes.skipped > 0 && `${formatCount(changes.skipped)} rows left out`,
    changes.kept_human > 0 && `${formatCount(changes.kept_human)} of yours kept`,
  ].filter(Boolean);
  return (
    <div role="status" className="grid gap-1">
      <p className={changes.stored > 0 ? "text-accent" : "text-attention"}>{parts.join(" · ")}</p>
      {changes.rejected_count > 0 && (
        <>
          <p className="text-attention">
            {formatCount(changes.rejected_count)} did not fit the column and were not stored:
          </p>
          <ul className="grid gap-0.5 text-muted">
            {changes.rejected.slice(0, LISTED).map((bad) => (
              <li key={`${bad.row}-${bad.value}`} className="break-words">
                Row {typeof bad.row === "number" ? bad.row + 1 : bad.row}: {bad.reason}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function Form({
  project,
  column,
  onImported,
  onClose,
}: {
  project: Project;
  column: Column;
  onImported: () => void;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [from, setFrom] = useState<"run" | "column">("run");
  const [run, setRun] = useState("");
  const [field, setField] = useState("");
  const runs = useQuery({
    queryKey: keys.runs(project.id),
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/runs", {
          params: { path: { project_id: project.id } },
        }),
      ),
  });
  const newest = [...(runs.data ?? [])].reverse();
  const runId = run || (newest[0]?.id ?? "");
  const fields = project.dataset?.columns ?? [];
  const dataColumn = field || (fields[0] ?? "");

  const take = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/projects/{project_id}/gold", {
          params: { path: { project_id: project.id } },
          body:
            from === "run"
              ? { column_id: column.id, from_run: runId }
              : { column_id: column.id, from_column: dataColumn },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: goldKeys.gold(project.id, column.id) });
      onImported();
    },
  });
  const source = from === "run" ? runId : dataColumn;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (source) take.mutate();
  };
  const choose = (next: "run" | "column") => {
    take.reset();
    setFrom(next);
  };

  return (
    <form onSubmit={submit} className="grid gap-3">
      <fieldset className="grid gap-1">
        <legend className="mb-1 font-semibold">Take labels from</legend>
        <label className="flex items-center gap-2">
          <input type="radio" name="from" checked={from === "run"} onChange={() => choose("run")} />
          A run’s reviews: accepted and edited answers
        </label>
        <label className="flex items-center gap-2">
          <input
            type="radio"
            name="from"
            checked={from === "column"}
            onChange={() => choose("column")}
          />
          A column of the data that holds the right answers
        </label>
      </fieldset>

      {from === "run" ? (
        newest.length === 0 ? (
          <p className="text-muted">
            {runs.isLoading ? "Loading runs…" : "This project has no runs yet."}
          </p>
        ) : (
          <Field label="Run">
            {(control) => (
              <Select
                {...control}
                value={runId}
                onChange={(e) => {
                  take.reset();
                  setRun(e.target.value);
                }}
              >
                {newest.map((item) => (
                  <option key={item.id} value={item.id}>
                    run {item.number} · {item.models.join(", ")}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        )
      ) : (
        <Field label="Data column" hint="A column the model is shown cannot be the answer key.">
          {(control) => (
            <Select
              {...control}
              value={dataColumn}
              onChange={(e) => {
                take.reset();
                setField(e.target.value);
              }}
            >
              {fields.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </Select>
          )}
        </Field>
      )}

      <InlineError error={runs.error ?? take.error} />
      {take.data && <Result changes={take.data} />}
      <div className="flex justify-end gap-2">
        <Button onClick={onClose}>{take.data ? "Done" : "Cancel"}</Button>
        <Button type="submit" variant="primary" disabled={!source || take.isPending}>
          {take.isPending ? "Importing…" : "Import"}
        </Button>
      </div>
    </form>
  );
}

export function ImportDialog({
  open,
  onClose,
  ...props
}: {
  project: Project;
  column: Column;
  open: boolean;
  onClose: () => void;
  onImported: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent
        title={`Import labels for ${props.column.name}`}
        description="Your earlier label of a row is replaced."
      >
        {open && <Form {...props} onClose={onClose} />}
      </DialogContent>
    </Dialog>
  );
}
