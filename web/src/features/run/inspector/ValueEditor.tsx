import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Input, Select, Textarea } from "@/components/ui/input";
import type { Editor } from "./editor";

/** Longer lists become a drop-down. */
const MOST_RADIOS = 8;

export function ValueEditor({
  editor,
  initial,
  pending,
  error,
  onSave,
  onCancel,
}: {
  editor: Editor;
  initial: string;
  pending: boolean;
  error: unknown;
  onSave: (value: string) => void;
  onCancel: () => void;
}) {
  const [value, setValue] = useState(() =>
    editor.kind === "choice" && !editor.options.includes(initial)
      ? (editor.options[0] ?? "")
      : initial,
  );
  const [invalid, setInvalid] = useState<Error | null>(null);
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    const control =
      form.current?.querySelector<HTMLElement>("input:checked") ??
      form.current?.querySelector<HTMLElement>("input, select, textarea");
    control?.focus();
  }, [editor.kind]);

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (editor.kind === "json") {
      try {
        JSON.parse(value);
      } catch {
        setInvalid(new Error("This is not valid JSON."));
        return;
      }
    }
    setInvalid(null);
    if (!pending) onSave(value);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "Escape") {
      event.preventDefault();
      onCancel();
    } else if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      submit();
    }
  };

  const common = { "aria-label": "New value", value, onKeyDown };
  return (
    <form ref={form} onSubmit={submit} className="grid gap-2" aria-label="Edit the answer">
      {editor.kind === "choice" && editor.options.length <= MOST_RADIOS ? (
        <fieldset className="grid gap-1">
          <legend className="sr-only">New value</legend>
          {editor.options.map((option) => (
            <label key={option} className="flex items-center gap-2">
              <input
                type="radio"
                name="value"
                value={option}
                checked={value === option}
                onChange={() => setValue(option)}
                onKeyDown={onKeyDown}
                className="accent-accent"
              />
              {option}
            </label>
          ))}
        </fieldset>
      ) : editor.kind === "choice" ? (
        <Select {...common} onChange={(event) => setValue(event.target.value)}>
          {editor.options.map((option) => (
            <option key={option}>{option}</option>
          ))}
        </Select>
      ) : editor.kind === "number" ? (
        <Input
          {...common}
          type="number"
          step="any"
          min={editor.minimum}
          max={editor.maximum}
          required
          onChange={(event) => setValue(event.target.value)}
        />
      ) : (
        <Textarea
          {...common}
          aria-invalid={invalid ? true : undefined}
          onChange={(event) => setValue(event.target.value)}
        />
      )}
      <InlineError error={invalid ?? error} />
      <div className="flex gap-2">
        <Button type="submit" variant="primary" size="sm" disabled={pending}>
          Save
        </Button>
        <Button size="sm" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
