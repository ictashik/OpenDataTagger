/**
 * In the column editor: whether the column makes images, and how (DESIGN §22).
 * Saving sends PATCH /api/columns/{id}. The route replaces `extra` wholesale,
 * so every other key of it is kept; an image column is also of type text.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent, type KeyboardEvent } from "react";
import { Link } from "react-router";
import { api, unwrap } from "@/api/client";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Checkbox, Input, Select, Textarea } from "@/components/ui/input";
import type { Column } from "@/features/columns/form";
import { keys, projectQuery } from "@/features/projects/data";
import { draftOf } from "@/features/references/lookup";
import type { ColumnPanelProps } from "@/shell/features";
import { imageOptionsQuery, type ImageOptions } from "./data";
import { ASPECT_PRESETS, STYLE_PRESETS } from "./presets";
import {
  draftFrom,
  errorsOf,
  extraFrom,
  presetOf,
  withPreset,
  type ImageDraft,
  type ImageErrors,
} from "./settings";
import { TryRow } from "./TryRow";
import { isImageSpec } from "./spec";

/** The list's entries, plus what the draft holds when no server has it. */
function choices(listed: { id: string; label: string }[], held: string) {
  const missing = held && !listed.some((entry) => entry.id === held);
  return missing ? [...listed, { id: held, label: `${held} (on no image server now)` }] : listed;
}

function Settings({
  draft,
  onChange,
  errors,
  options,
  names,
}: {
  draft: ImageDraft;
  onChange: (draft: ImageDraft) => void;
  errors: ImageErrors;
  options: ImageOptions | undefined;
  /** The columns a file can be named from. */
  names: string[];
}) {
  const set = <K extends keyof ImageDraft>(key: K, value: ImageDraft[K]) =>
    onChange({ ...draft, [key]: value });
  const models = options?.models ?? [];
  const loras = (options?.loras ?? []).filter((lora) => lora.downloaded);
  const schedulers = choices(
    (options?.schedulers ?? []).map((s) => ({ id: s.key, label: s.label })),
    draft.scheduler,
  );

  /** A model brings the size and numbers it was made for, as in v1. */
  const chooseModel = (id: string) => {
    const model = models.find((m) => m.id === id);
    onChange({
      ...draft,
      model: id,
      width: model?.default_width ? String(model.default_width) : draft.width,
      height: model?.default_height ? String(model.default_height) : draft.height,
      steps: model?.default_steps ? String(model.default_steps) : draft.steps,
      guidance:
        model?.default_guidance === null || model?.default_guidance === undefined
          ? draft.guidance
          : String(model.default_guidance),
    });
  };

  const number = (key: "width" | "height" | "steps" | "guidance" | "seed" | "numImages") => ({
    value: draft[key],
    inputMode: (key === "guidance" ? "decimal" : "numeric") as "decimal" | "numeric",
    onChange: (event: { target: { value: string } }) => set(key, event.target.value),
  });

  return (
    <div className="grid gap-3">
      <div className="grid gap-2 sm:grid-cols-2">
        <Field label="Image model" error={errors.model}>
          {(control) => (
            <Select {...control} value={draft.model} onChange={(e) => chooseModel(e.target.value)}>
              <option value="">Choose a model</option>
              {choices(models, draft.model).map((model) => (
                <option key={model.id} value={model.id}>
                  {model.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Scheduler" hint="The sampler.">
          {(control) => (
            <Select
              {...control}
              value={draft.scheduler}
              onChange={(e) => set("scheduler", e.target.value)}
            >
              {schedulers.map((scheduler) => (
                <option key={scheduler.id} value={scheduler.id}>
                  {scheduler.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
      </div>

      <Field label="Style preset" hint="Fills the negative prompt, steps and guidance.">
        {(control) => (
          <Select
            {...control}
            value={presetOf(draft)?.name ?? "None"}
            onChange={(e) => onChange(withPreset(draft, e.target.value))}
          >
            {STYLE_PRESETS.map((preset) => (
              <option key={preset.name} value={preset.name}>
                {preset.name}
              </option>
            ))}
          </Select>
        )}
      </Field>

      <Field label="Negative prompt" hint="What the picture should not show.">
        {(control) => (
          <Textarea
            {...control}
            rows={2}
            className="min-h-14"
            value={draft.negativePrompt}
            onChange={(e) => set("negativePrompt", e.target.value)}
          />
        )}
      </Field>

      <fieldset className="grid gap-2">
        <legend className="mb-1 font-semibold">Size and sampling</legend>
        <div role="group" aria-label="Aspect presets" className="flex flex-wrap gap-1">
          {ASPECT_PRESETS.map((preset) => (
            <Button
              key={preset.label}
              size="sm"
              aria-pressed={
                Number(draft.width) === preset.width && Number(draft.height) === preset.height
              }
              className="aria-pressed:border-accent"
              title={`${preset.width} × ${preset.height}`}
              onClick={() =>
                onChange({ ...draft, width: String(preset.width), height: String(preset.height) })
              }
            >
              {preset.label}
            </Button>
          ))}
        </div>
        <div className="grid grid-cols-3 gap-2">
          <Field label="Width" error={errors.width}>
            {(control) => <Input {...control} {...number("width")} />}
          </Field>
          <Field label="Height" error={errors.height}>
            {(control) => <Input {...control} {...number("height")} />}
          </Field>
          <Field label="Steps" error={errors.steps}>
            {(control) => <Input {...control} {...number("steps")} />}
          </Field>
          <Field label="Guidance" error={errors.guidance}>
            {(control) => <Input {...control} {...number("guidance")} />}
          </Field>
          <Field label="Seed" error={errors.seed}>
            {(control) => <Input {...control} {...number("seed")} placeholder="random" />}
          </Field>
          <Field label="Images per cell" error={errors.numImages}>
            {(control) => <Input {...control} {...number("numImages")} />}
          </Field>
        </div>
      </fieldset>

      <fieldset className="grid justify-items-start gap-1.5">
        <legend className="mb-1 font-semibold">Style add-ons (LoRA)</legend>
        {draft.loras.map((lora, index) => (
          <div key={index} className="flex w-full flex-wrap items-center gap-2">
            <Select
              aria-label={`Add-on ${index + 1}`}
              className="min-w-0 flex-1"
              value={lora.id}
              onChange={(e) =>
                set(
                  "loras",
                  draft.loras.map((l, i) => (i === index ? { ...l, id: e.target.value } : l)),
                )
              }
            >
              <option value="">Choose an add-on</option>
              {choices(loras, lora.id).map((entry) => (
                <option key={entry.id} value={entry.id}>
                  {entry.label}
                </option>
              ))}
            </Select>
            <label className="flex items-center gap-1.5 text-muted">
              strength
              <Input
                aria-label={`Strength of add-on ${index + 1}`}
                inputMode="decimal"
                className="w-16"
                value={lora.scale}
                onChange={(e) =>
                  set(
                    "loras",
                    draft.loras.map((l, i) => (i === index ? { ...l, scale: e.target.value } : l)),
                  )
                }
              />
            </label>
            <Button
              size="sm"
              variant="ghost"
              aria-label={`Remove add-on ${index + 1}`}
              onClick={() =>
                set(
                  "loras",
                  draft.loras.filter((_, i) => i !== index),
                )
              }
            >
              Remove
            </Button>
          </div>
        ))}
        <Button
          size="sm"
          disabled={loras.length === 0}
          onClick={() => set("loras", [...draft.loras, { id: loras[0].id, scale: "1" }])}
        >
          + Add an add-on
        </Button>
        {loras.length === 0 && (
          <p className="text-muted">No add-on is downloaded on an image server.</p>
        )}
        {errors.loras && (
          <p role="alert" className="text-failed">
            {errors.loras}
          </p>
        )}
      </fieldset>

      <div className="grid gap-2 sm:grid-cols-2">
        <Field label="Name files from" hint="Used in exports and zips.">
          {(control) => (
            <Select
              {...control}
              value={draft.nameFrom}
              onChange={(e) => set("nameFrom", e.target.value)}
            >
              <option value="">The row number</option>
              {[...names, ...(draft.nameFrom && !names.includes(draft.nameFrom) ? [draft.nameFrom] : [])].map(
                (name) => (
                  <option key={name}>{name}</option>
                ),
              )}
            </Select>
          )}
        </Field>
        <Field label="File format">
          {(control) => (
            <Select
              {...control}
              value={draft.format}
              onChange={(e) => set("format", e.target.value as ImageDraft["format"])}
            >
              <option value="png">PNG</option>
              <option value="jpg">JPEG</option>
            </Select>
          )}
        </Field>
      </div>
    </div>
  );
}

export default function ImagesColumnPanel({ projectId, column }: ColumnPanelProps) {
  const queryClient = useQueryClient();
  const spec = column.spec;
  const held = JSON.stringify(spec.extra);
  const [draft, setDraft] = useState<ImageDraft>(() => draftFrom(spec.extra));
  const [tried, setTried] = useState(false);
  // The server's copy is the truth: when the saved settings change, so does the draft.
  const [seen, setSeen] = useState(held);
  if (held !== seen) {
    setSeen(held);
    setDraft(draftFrom(spec.extra));
    setTried(false);
  }

  const project = useQuery(projectQuery(projectId));
  const columns = useQuery({
    queryKey: keys.columns(projectId),
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/columns", {
          params: { path: { project_id: projectId } },
        }),
      ),
  });
  const options = useQuery({ ...imageOptionsQuery, enabled: draft.enabled });

  const dirty = JSON.stringify(draft) !== JSON.stringify(draftFrom(spec.extra));
  const errors = errorsOf(draft);

  const save = useMutation({
    mutationFn: () =>
      unwrap(
        api.PATCH("/api/columns/{column_id}", {
          params: { path: { column_id: column.id } },
          body: {
            extra: extraFrom(spec.extra, draft),
            ...(draft.enabled && spec.type !== "text"
              ? { type: "text", options: [], minimum: null, maximum: null, json_schema: null }
              : {}),
            ...(draft.enabled && spec.explain ? { explain: false } : {}),
          },
        }),
      ),
    onSuccess: (result: Column) => {
      queryClient.setQueryData<Column[]>(keys.columns(projectId), (list = []) =>
        list.map((c) => (c.id === result.id ? result : c)),
      );
      void queryClient.invalidateQueries({ queryKey: keys.project(projectId) });
    },
  });

  const change = (next: ImageDraft) => {
    save.reset();
    setDraft(next);
  };
  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    setTried(true);
    if (dirty && !save.isPending && Object.keys(errors).length === 0) save.mutate();
  };
  const keyDown = (event: KeyboardEvent) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) submit(event);
  };

  const saved = isImageSpec(spec);
  const names = [
    ...(project.data?.dataset?.columns ?? []),
    ...(columns.data ?? [])
      .filter((c) => c.id !== column.id && !isImageSpec(c.spec))
      .map((c) => c.name),
  ];
  const failures = options.data?.errors ?? [];

  return (
    // TryRow stays outside the form: its dialog has a form of its own, whose
    // events would otherwise reach this one.
    <section aria-label="Images" className="mt-4 grid gap-3 border-t border-line pt-3">
      <h2 className="font-sans font-semibold">Images</h2>
      {/* eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- ⌘↵ saves */}
      <form aria-label="Image settings" onSubmit={submit} onKeyDown={keyDown} className="grid gap-3">
      <label className="flex items-center gap-2">
        <Checkbox
          checked={draft.enabled}
          onChange={(e) => change({ ...draft, enabled: e.target.checked })}
        />
        This column makes images from its prompt
      </label>

      {draft.enabled && (
        <>
          <p className="text-muted">
            The prompt above is sent alone to an image server. The run’s chat models are not used
            for it.
          </p>
          {!saved && spec.type !== "text" && (
            <p className="text-attention">
              Saving changes the answer type to Text: the value is the picture’s file.
            </p>
          )}
          {!saved && spec.extra["quality"] !== undefined && (
            <p className="text-attention">
              Saving removes this column’s quality settings: a column that makes images has none.
            </p>
          )}
          {!saved && draftOf(spec.extra).on && (
            <p className="text-attention">
              Saving stops this column looking things up in the reference files: a column that makes
              images looks nothing up.
            </p>
          )}
          <InlineError error={options.error} />
          {failures.map((failure) => (
            <p key={failure.host} className="break-words text-attention">
              The image server {failure.host} could not be asked: {failure.detail}
            </p>
          ))}
          {options.data && options.data.models.length === 0 && failures.length === 0 && (
            <p className="text-attention">
              No image model is available. Add an image server and download a model:{" "}
              <Link to="/fleet" className="underline">
                open Fleet
              </Link>
              .
            </p>
          )}
          <Settings
            draft={draft}
            onChange={change}
            errors={tried ? errors : {}}
            options={options.data}
            names={names}
          />
        </>
      )}
      {!draft.enabled && saved && (
        <p className="text-attention">
          Saving turns this into an ordinary text column. Pictures already made stay.
        </p>
      )}

      <InlineError error={save.error} />
      {(draft.enabled || saved) && (
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" variant="primary" disabled={!dirty || save.isPending}>
            {save.isPending ? "Saving…" : "Save image settings"}
          </Button>
          {dirty && (
            <Button variant="ghost" onClick={() => change(draftFrom(spec.extra))}>
              Revert
            </Button>
          )}
          <span role="status" className="mr-auto text-muted">
            {dirty ? "Unsaved image settings" : "Saved"}
          </span>
          <Link to={`/projects/${projectId}/gallery`} className="underline">
            Open the gallery
          </Link>
        </div>
      )}
      </form>
      {saved && project.data && columns.data && (
        <TryRow
          project={project.data}
          columns={columns.data}
          column={column}
          disabled={dirty || !draft.enabled || Object.keys(errors).length > 0}
        />
      )}
    </section>
  );
}
