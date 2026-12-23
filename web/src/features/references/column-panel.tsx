/**
 * In the column editor: whether the column looks things up in the project's
 * reference files, and how many passages go with each row (§23). Saving sends
 * PATCH /api/columns/{id} with only {extra: …}: the route replaces `extra`
 * wholesale, so every other key of it is kept.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, unwrap } from "@/api/client";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Checkbox, Input, Textarea } from "@/components/ui/input";
import type { Column } from "@/features/columns/form";
import { keys } from "@/features/projects/data";
import type { ColumnPanelProps } from "@/shell/features";
import { draftOf, lookupOf, type LookupDraft } from "./lookup";
import { referencesQuery } from "./data";

export default function ReferencesColumnPanel({ projectId, column }: ColumnPanelProps) {
  const queryClient = useQueryClient();
  const extra = column.spec.extra;
  const [draft, setDraft] = useState<LookupDraft>(() => draftOf(extra));
  const [seen, setSeen] = useState(extra);
  if (extra !== seen) {
    setSeen(extra);
    setDraft(draftOf(extra));
  }
  const references = useQuery(referencesQuery(projectId));

  const saved = draftOf(extra);
  const dirty =
    draft.on !== saved.on ||
    (draft.on && (draft.topK !== saved.topK || draft.from.trim() !== saved.from));
  const lookup = lookupOf(draft, extra);

  const list = column.spec.type === "category";
  const looked = lookup.retrieval?.["options_from"] !== undefined;
  // A list column that stops taking its options from the files needs its own again.
  const needsOptions = list && !looked && column.spec.options.length === 0;
  const options = draft.options
    .split("\n")
    .map((option) => option.trim())
    .filter(Boolean);

  const save = useMutation({
    mutationFn: () => {
      const next = { ...extra };
      // What v1 wrote would turn the lookup back on.
      delete next["RetrievalConfig"];
      if (lookup.retrieval) next["retrieval"] = lookup.retrieval;
      else delete next["retrieval"];
      return unwrap(
        api.PATCH("/api/columns/{column_id}", {
          params: { path: { column_id: column.id } },
          body: {
            extra: next,
            // One request: a list column has its own options or the files', not both.
            ...(looked ? { options: [] } : needsOptions ? { options } : {}),
          },
        }),
      );
    },
    onSuccess: (result: Column) => {
      queryClient.setQueryData<Column[]>(keys.columns(projectId), (list = []) =>
        list.map((c) => (c.id === result.id ? result : c)),
      );
      void queryClient.invalidateQueries({ queryKey: keys.project(projectId) });
    },
  });

  const change = (next: LookupDraft) => {
    save.reset();
    setDraft(next);
  };

  // An image column never looks anything up.
  if ("image" in extra) return null;
  const files = references.data?.files;

  return (
    <section aria-label="Reference data" className="mt-4 grid gap-2 border-t border-line pt-3">
      <h2 className="font-sans font-semibold">Reference data</h2>
      <label className="flex items-center gap-2">
        <Checkbox checked={draft.on} onChange={(e) => change({ ...draft, on: e.target.checked })} />
        Look things up in the reference files
      </label>
      {draft.on && (
        <div className="grid gap-2 border-l border-line pl-3">
          <Field
            label="Passages per row"
            error={lookup.error}
            hint="The closest ones to the row's context go just before the task."
          >
            {(control) => (
              <Input
                {...control}
                inputMode="numeric"
                className="w-24"
                value={draft.topK}
                onChange={(e) => change({ ...draft, topK: e.target.value })}
              />
            )}
          </Field>
          {list && (
            <Field
              label="Take the options from a reference column"
              hint="For a code list too long to type: the answers offered for a row are that column's values in the passages found. Saving replaces your own options with them; leave empty to keep yours."
            >
              {(control) => (
                <Input
                  {...control}
                  value={draft.from}
                  onChange={(e) => change({ ...draft, from: e.target.value })}
                />
              )}
            </Field>
          )}
          {files?.length === 0 && (
            <p className="text-attention">
              The project has no reference files, so a run cannot start.
            </p>
          )}
          <p>
            <Link to={`/projects/${projectId}/references`} className="text-accent underline">
              {files?.length
                ? `${files.length} reference ${files.length === 1 ? "file" : "files"}`
                : "Add a reference file"}
            </Link>
          </p>
        </div>
      )}

      {needsOptions && dirty && (
        <Field label="Options of this column" hint="One per line.">
          {(control) => (
            <Textarea
              {...control}
              rows={4}
              value={draft.options}
              onChange={(e) => change({ ...draft, options: e.target.value })}
            />
          )}
        </Field>
      )}
      <InlineError error={save.error} />
      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="primary"
          disabled={
            save.isPending ||
            !dirty ||
            lookup.error !== undefined ||
            (needsOptions && options.length === 0)
          }
          onClick={() => save.mutate()}
        >
          {save.isPending ? "Saving…" : "Save reference data"}
        </Button>
        <span role="status" className="text-muted">
          {dirty ? "Unsaved reference settings" : "Reference settings saved"}
        </span>
      </div>
    </section>
  );
}
