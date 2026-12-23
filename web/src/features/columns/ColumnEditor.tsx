import { useRef, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Checkbox, Input, Select, Textarea } from "@/components/ui/input";
import { OPS, TYPES, type AnswerType, type Draft, type Errors, type Op, type Think } from "./form";

/** `{Column}` names in the prompt that the model will not see filled in. */
function unfilled(prompt: string, known: string[], visible: string[]): string[] {
  return known.filter((name) => prompt.includes(`{${name}}`) && !visible.includes(name));
}

export function ColumnEditor({
  draft,
  onChange,
  errors,
  inputs,
  earlier,
  later,
  projectContext,
  dirty,
  saving,
  saveError,
  isNew,
  image = false,
  optionsFrom,
  onSave,
  onRevert,
  extraActions,
}: {
  draft: Draft;
  onChange: (draft: Draft) => void;
  errors: Errors;
  /** Input columns of the data. */
  inputs: string[];
  /** Names of the outputs before this one, and after it. */
  earlier: string[];
  later: string[];
  projectContext: string[] | null;
  dirty: boolean;
  saving: boolean;
  saveError: unknown;
  isNew: boolean;
  /** The column makes pictures: no answer type, no model settings. */
  image?: boolean;
  onSave: () => void;
  onRevert: () => void;
  extraActions?: ReactNode;
  /** The reference column the options are taken from (§23), if any. */
  optionsFrom?: string;
}) {
  const prompt = useRef<HTMLTextAreaElement>(null);
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) =>
    onChange({ ...draft, [key]: value });

  const available = [...inputs, ...earlier];
  const defaults = [...inputs.filter((c) => !projectContext || projectContext.includes(c)), ...earlier];
  const visible =
    draft.contextMode === "none"
      ? []
      : draft.contextMode === "chosen" && available.some((c) => draft.context.includes(c))
        ? available.filter((c) => draft.context.includes(c))
        : defaults;
  const hidden = unfilled(draft.prompt, [...available, ...later], visible);
  /** What the prompt names and this column could see. */
  const named = available.filter((name) => draft.prompt.includes(`{${name}}`));

  const insert = (name: string) => {
    const box = prompt.current;
    const start = box?.selectionStart ?? draft.prompt.length;
    const end = box?.selectionEnd ?? start;
    set("prompt", `${draft.prompt.slice(0, start)}{${name}}${draft.prompt.slice(end)}`);
    requestAnimationFrame(() => {
      box?.focus();
      box?.setSelectionRange(start + name.length + 2, start + name.length + 2);
    });
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    onSave();
  };
  const keys = (event: KeyboardEvent) => {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      onSave();
    }
  };

  return (
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- ⌘↵ saves
    <form aria-label="Column settings" onSubmit={submit} onKeyDown={keys} className="grid gap-3">
      <div className="grid grid-cols-2 gap-2">
        <Field label="Name" error={errors.name}>
          {(control) => (
            <Input {...control} value={draft.name} onChange={(e) => set("name", e.target.value)} />
          )}
        </Field>
        {image ? (
          <p className="self-end pb-1.5 text-muted">Answer: a picture (see Images below).</p>
        ) : (
          <Field label="Answer type">
            {(control) => (
              <Select
                {...control}
                value={draft.type}
                onChange={(e) => set("type", e.target.value as AnswerType)}
              >
                {TYPES.map((type) => (
                  <option key={type.value} value={type.value}>
                    {type.label}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        )}
      </div>

      <div className="grid gap-1">
        <Field
          label="Prompt"
          error={errors.prompt}
          hint={
            hidden.length > 0 && (
              <span className="text-attention">
                {hidden.map((name) => `{${name}}`).join(", ")} will be sent as written: not in this
                column’s context.
              </span>
            )
          }
        >
          {(control) => (
            <Textarea
              {...control}
              ref={prompt}
              rows={5}
              value={draft.prompt}
              onChange={(e) => set("prompt", e.target.value)}
            />
          )}
        </Field>
        {available.length > 0 && (
          <div className="flex flex-wrap items-center gap-1">
            <span className="text-muted">Insert:</span>
            {available.map((name) => (
              <Button key={name} size="sm" onClick={() => insert(name)}>
                {`{${name}}`}
              </Button>
            ))}
          </div>
        )}
      </div>

      {draft.type === "category" && (
        <Field
          label="Options"
          error={errors.options}
          hint={
            optionsFrom
              ? `Leave empty: they are the values of “${optionsFrom}” in the reference passages.`
              : "One per line."
          }
        >
          {(control) => (
            <Textarea
              {...control}
              rows={4}
              value={draft.options}
              onChange={(e) => set("options", e.target.value)}
            />
          )}
        </Field>
      )}
      {draft.type === "number" && (
        <div className="grid grid-cols-2 gap-2">
          <Field label="Minimum" error={errors.minimum} hint="Optional.">
            {(control) => (
              <Input
                {...control}
                inputMode="decimal"
                value={draft.minimum}
                onChange={(e) => set("minimum", e.target.value)}
              />
            )}
          </Field>
          <Field label="Maximum" error={errors.maximum} hint="Optional.">
            {(control) => (
              <Input
                {...control}
                inputMode="decimal"
                value={draft.maximum}
                onChange={(e) => set("maximum", e.target.value)}
              />
            )}
          </Field>
        </div>
      )}
      {draft.type === "json" && (
        <Field label="JSON schema of the answer" error={errors.jsonSchema}>
          {(control) => (
            <Textarea
              {...control}
              rows={8}
              spellCheck={false}
              value={draft.jsonSchema}
              onChange={(e) => set("jsonSchema", e.target.value)}
            />
          )}
        </Field>
      )}

      <fieldset className="grid gap-1">
        <legend className="mb-1 font-semibold">Context: what the model sees of the row</legend>
        {(
          [
            ["default", "The project’s columns and every earlier output"],
            ["chosen", "Only the columns I choose"],
            ["none", "Nothing but the prompt"],
          ] as const
        ).map(([mode, label]) => (
          <label key={mode} className="flex items-center gap-2">
            <input
              type="radio"
              name="context"
              checked={draft.contextMode === mode}
              onChange={() => set("contextMode", mode)}
            />
            {label}
          </label>
        ))}
        {draft.contextMode === "chosen" && (
          <div
            role="group"
            aria-label="Context columns"
            className="flex flex-wrap gap-x-4 gap-y-1 pl-5"
          >
            {available.map((name) => (
              <label key={name} className="flex items-center gap-1.5">
                <Checkbox
                  checked={draft.context.includes(name)}
                  onChange={(e) =>
                    set(
                      "context",
                      e.target.checked
                        ? [...draft.context, name]
                        : draft.context.filter((c) => c !== name),
                    )
                  }
                />
                {name}
              </label>
            ))}
            {!available.some((c) => draft.context.includes(c)) && (
              <p className="w-full text-attention">
                Nothing chosen: the default context is used instead.
              </p>
            )}
          </div>
        )}
        <div>
          <Button
            size="sm"
            disabled={named.length === 0}
            title={named.length === 0 ? "The prompt names no column: write {Column} in it" : undefined}
            onClick={() => onChange({ ...draft, contextMode: "chosen", context: named })}
          >
            Choose the columns the prompt names
          </Button>
        </div>
      </fieldset>

      <fieldset className="grid gap-2">
        <legend className="mb-1 font-semibold">Condition</legend>
        <label className="flex items-center gap-2">
          <Checkbox
            checked={draft.conditionOn}
            onChange={(e) => set("conditionOn", e.target.checked)}
          />
          Only answer some rows
        </label>
        {draft.conditionOn && (
          <div className="grid gap-2 border-l border-line pl-3">
            <div className="grid grid-cols-3 gap-2">
              <Field label="When" error={errors.field}>
                {(control) => (
                  <Select
                    {...control}
                    value={draft.field}
                    onChange={(e) => set("field", e.target.value)}
                  >
                    <option value="">Choose a column</option>
                    {available.map((name) => (
                      <option key={name}>{name}</option>
                    ))}
                    {draft.field && !available.includes(draft.field) && (
                      <option>{draft.field}</option>
                    )}
                  </Select>
                )}
              </Field>
              <Field label="Test">
                {(control) => (
                  <Select
                    {...control}
                    value={draft.op}
                    onChange={(e) => set("op", e.target.value as Op)}
                  >
                    {OPS.map((op) => (
                      <option key={op.value} value={op.value}>
                        {op.label}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              {OPS.find((op) => op.value === draft.op)?.needsValue && (
                <Field label="Value">
                  {(control) => (
                    <Input
                      {...control}
                      value={draft.value}
                      onChange={(e) => set("value", e.target.value)}
                    />
                  )}
                </Field>
              )}
            </div>
            {later.includes(draft.field) && (
              <p className="text-attention">
                {draft.field} comes after this column, so it has no value yet when this one is
                answered. Move it up.
              </p>
            )}
            <Field label="Other rows get" hint="Stored without asking a model.">
              {(control) => (
                <Input
                  {...control}
                  value={draft.fallback}
                  onChange={(e) => set("fallback", e.target.value)}
                />
              )}
            </Field>
            <label className="flex items-center gap-2">
              <Checkbox
                checked={draft.sendContext}
                onChange={(e) => set("sendContext", e.target.checked)}
              />
              Also send that column’s prompt and answer
            </label>
          </div>
        )}
      </fieldset>

      <fieldset className="grid gap-2" hidden={image}>
        <legend className="mb-1 font-semibold">Model settings</legend>
        <label className="flex items-center gap-2">
          <Checkbox checked={draft.explain} onChange={(e) => set("explain", e.target.checked)} />
          Ask for a short explanation with each answer
        </label>
        <div className="grid grid-cols-3 gap-2">
          <Field label="Thinking">
            {(control) => (
              <Select
                {...control}
                value={draft.think}
                onChange={(e) => set("think", e.target.value as Think)}
              >
                {["off", "low", "medium", "high"].map((level) => (
                  <option key={level}>{level}</option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Temperature" error={errors.temperature}>
            {(control) => (
              <Input
                {...control}
                inputMode="decimal"
                value={draft.temperature}
                onChange={(e) => set("temperature", e.target.value)}
              />
            )}
          </Field>
          <Field label="Max tokens" error={errors.answerLimit}>
            {(control) => (
              <Input
                {...control}
                inputMode="numeric"
                placeholder="automatic"
                value={draft.answerLimit}
                onChange={(e) => set("answerLimit", e.target.value)}
              />
            )}
          </Field>
        </div>
      </fieldset>

      <InlineError error={saveError} />
      <div className="sticky bottom-0 flex flex-wrap items-center gap-2 border-t border-line bg-bg py-2">
        <Button type="submit" variant="primary" disabled={saving || (!dirty && !isNew)}>
          {saving ? "Saving…" : isNew ? "Add column" : "Save"}
        </Button>
        {(dirty || isNew) && (
          <Button variant="ghost" onClick={onRevert}>
            {isNew ? "Cancel" : "Revert"}
          </Button>
        )}
        <span role="status" className="mr-auto text-muted">
          {dirty ? "Unsaved changes" : isNew ? "" : "Saved"}
        </span>
        {extraActions}
      </div>
    </form>
  );
}
