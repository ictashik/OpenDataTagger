/**
 * In the column editor: how more than one model checks this column's answers
 * (DESIGN §20). One mode at a time; the run's models give the first answer in
 * all three. Saving sends PATCH /api/columns/{id} with only {extra: …}: the
 * route replaces `extra` wholesale, so every other key of it is kept.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, unwrap } from "@/api/client";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Checkbox, Input, Select } from "@/components/ui/input";
import type { Column } from "@/features/columns/form";
import { isImageSpec } from "@/features/images/spec";
import { keys, projectQuery } from "@/features/projects/data";
import { knownModels } from "@/features/projects/machines";
import type { ColumnPanelProps } from "@/shell/features";
import {
  buildQuality,
  draftOf,
  isList,
  maxCallsOf,
  same,
  tagsOf,
  unrecognized,
  warningsOf,
  type QualityDraft,
} from "./quality";

const MODES: { value: QualityDraft["mode"]; label: string; sentence: string }[] = [
  { value: "none", label: "One call", sentence: "The run's models answer." },
  {
    value: "cascade",
    label: "Cascade",
    sentence: "A doubtful first answer is replaced by the answer of the models it is escalated to.",
  },
  {
    value: "consensus",
    label: "Consensus",
    sentence: "Every voter answers the same question; the most frequent answer wins.",
  },
  { value: "verify", label: "Verify", sentence: "A second model says whether the answer is right; it only flags." },
];

export default function QualityColumnPanel({ projectId, column }: ColumnPanelProps) {
  const queryClient = useQueryClient();
  const extra = column.spec.extra;
  const [draft, setDraft] = useState<QualityDraft>(() => draftOf(extra));
  // The server's copy is the truth: when the saved column changes, so does the draft.
  const [seen, setSeen] = useState(extra);
  if (extra !== seen) {
    setSeen(extra);
    setDraft(draftOf(extra));
  }

  // The model tags the fleet knows, for the hints (the same query the start dialog uses).
  const hosts = useQuery({
    queryKey: keys.hosts,
    queryFn: () => unwrap(api.GET("/api/hosts")),
    refetchOnMount: "always",
  });
  const project = useQuery(projectQuery(projectId));
  const known = hosts.data ? knownModels(hosts.data, project.data?.allowed_machines ?? null) : [];
  const withKnown = (hint: string) =>
    known.length > 0 ? `${hint} The fleet knows: ${known.join(", ")}.` : hint;

  const dirty = !same(draft, draftOf(extra));
  const warnings = [
    ...(unrecognized(extra)
      ? ["This column holds quality settings this screen does not know; saving replaces them."]
      : []),
    ...warningsOf(draft, column.spec),
  ];

  const save = useMutation({
    mutationFn: () => {
      const next = { ...extra };
      const quality = buildQuality(draft);
      if (quality) next["quality"] = quality;
      else delete next["quality"];
      return unwrap(
        api.PATCH("/api/columns/{column_id}", {
          params: { path: { column_id: column.id } },
          body: { extra: next },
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

  const change = (next: QualityDraft) => {
    save.reset();
    setDraft(next);
  };

  const calls = maxCallsOf(draft);
  const type = column.spec.type;
  // One call makes a picture; a column that does has no quality mode.
  if (isImageSpec(column.spec)) return null;

  return (
    <section aria-label="Quality" className="mt-4 grid gap-2 border-t border-line pt-3">
      <h2 className="font-sans font-semibold">Quality</h2>
      <p className="text-muted">The run's models give the first answer in every mode.</p>

      <fieldset className="grid gap-1">
        <legend className="mb-1 font-semibold">Mode</legend>
        {MODES.map(({ value, label, sentence }) => (
          <label key={value} className="flex items-baseline gap-2">
            <input
              type="radio"
              name="quality-mode"
              checked={draft.mode === value}
              onChange={() => change({ ...draft, mode: value })}
            />
            <span>
              <span className="font-medium">{label}</span> — {sentence}
            </span>
          </label>
        ))}
      </fieldset>

      {draft.mode === "cascade" && (
        <div className="grid gap-2 border-l border-line pl-3">
          <Field
            label="Escalate to"
            hint={withKnown("Model tags, comma-separated.")}
          >
            {(control) => (
              <Input {...control} value={draft.to} onChange={(e) => change({ ...draft, to: e.target.value })} />
            )}
          </Field>
          {(type === "bool" || type === "category") && (
            <div
              role="group"
              aria-label="First answers handed on"
              className="flex flex-wrap gap-x-4 gap-y-1"
            >
              {(type === "bool" ? ["yes", "no"] : column.spec.options).map((value) => (
                <label key={value} className="flex items-center gap-1.5">
                  <Checkbox
                    checked={draft.values.includes(value)}
                    onChange={(e) =>
                      change({
                        ...draft,
                        values: e.target.checked
                          ? [...draft.values, value]
                          : draft.values.filter((v) => v !== value),
                      })
                    }
                  />
                  {value}
                </label>
              ))}
            </div>
          )}
          <label className="flex items-center gap-2">
            <Checkbox
              checked={draft.notSure}
              onChange={(e) => change({ ...draft, notSure: e.target.checked })}
            />
            Also when the model says it is not sure
          </label>
        </div>
      )}

      {draft.mode === "consensus" && (
        <div className="grid gap-2 border-l border-line pl-3">
          <Field
            label="Voters"
            hint={withKnown('Model tags, comma-separated. The tag "same" asks the run\'s model once more.')}
          >
            {(control) => (
              <Input {...control} value={draft.voters} onChange={(e) => change({ ...draft, voters: e.target.value })} />
            )}
          </Field>
          <Field
            label="How many must agree"
            hint={`From 1 to ${1 + tagsOf(draft.voters).length}; all of them by default.`}
          >
            {(control) => (
              <Input
                {...control}
                inputMode="numeric"
                className="w-24"
                value={draft.minAgree}
                onChange={(e) => change({ ...draft, minAgree: e.target.value })}
              />
            )}
          </Field>
        </div>
      )}

      {draft.mode === "verify" && (
        <div className="grid gap-2 border-l border-line pl-3">
          <Field label="Checked by" hint={withKnown("Model tags that check the answer, comma-separated.")}>
            {(control) => (
              <Input {...control} value={draft.by} onChange={(e) => change({ ...draft, by: e.target.value })} />
            )}
          </Field>
          <div className="grid gap-2 sm:grid-cols-2">
            <Field
              label="Checker's thinking"
              hint="Separate from the column's. Some models cannot turn it off."
            >
              {(control) => (
                <Select
                  {...control}
                  value={draft.checkThink}
                  onChange={(e) => change({ ...draft, checkThink: e.target.value })}
                >
                  {["off", "low", "medium", "high"].map((level) => (
                    <option key={level}>{level}</option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Checker's max tokens" hint="Never fewer than 512.">
              {(control) => (
                <Input
                  {...control}
                  inputMode="numeric"
                  placeholder="automatic"
                  value={draft.checkTokens}
                  onChange={(e) => change({ ...draft, checkTokens: e.target.value })}
                />
              )}
            </Field>
          </div>
          {/* Also while ticked, so it can be unticked when the column is no list. */}
          {(isList(column.spec) || draft.items) && (
            <label className="flex items-center gap-2">
              <Checkbox
                checked={draft.items}
                onChange={(e) => change({ ...draft, items: e.target.checked })}
              />
              Check each item of the list with its own call
            </label>
          )}
        </div>
      )}

      <p className="text-muted tabular-nums">
        {draft.mode === "verify" && draft.items
          ? "For one cell: a call for the answer, then one for each item of the list"
          : `Up to ${calls} ${calls === 1 ? "call" : "calls"} for one cell`}
      </p>
      {warnings.map((warning) => (
        <p key={warning} className="text-attention">
          {warning}
        </p>
      ))}

      <InlineError error={save.error} />
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="primary" disabled={save.isPending || !dirty} onClick={() => save.mutate()}>
          {save.isPending ? "Saving…" : "Save quality"}
        </Button>
        <span role="status" className="text-muted">
          {dirty ? "Unsaved quality changes" : save.isPending ? "Saving…" : "Quality saved"}
        </span>
      </div>
    </section>
  );
}