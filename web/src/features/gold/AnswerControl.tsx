/**
 * One control per answer type (DESIGN §21). Yes/no and lists answer with one
 * key or click; text, numbers and JSON save with ↵ (⌘↵ for JSON).
 */
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input, Textarea } from "@/components/ui/input";
import { Kbd } from "@/components/ui/kbd";
import type { Column } from "./data";

export interface Choice {
  value: string;
  label: string;
  keys: string[];
}

/** The fixed answers of a column, with their keys; none for typed answers. */
export function choicesOf(spec: Column["spec"]): Choice[] {
  if (spec.type === "bool") {
    return [
      { value: "yes", label: "Yes", keys: ["y", "1"] },
      { value: "no", label: "No", keys: ["n", "2"] },
    ];
  }
  if (spec.type === "category") {
    return (spec.options ?? []).map((option, index) => ({
      value: option,
      label: option,
      keys: index < 9 ? [String(index + 1)] : [],
    }));
  }
  return [];
}

const HINT: Partial<Record<Column["spec"]["type"], string>> = {
  text: "↵ saves, Shift ↵ starts a new line",
  number: "↵ saves",
  json: "⌘↵ or Ctrl ↵ saves",
};

function Typed({
  spec,
  initial,
  busy,
  onAnswer,
}: {
  spec: Column["spec"];
  initial: string;
  busy: boolean;
  onAnswer: (value: string) => void;
}) {
  const [text, setText] = useState(initial);
  const field = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  useEffect(() => field.current?.focus(), []);
  const filled = text.trim() !== "";
  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (filled && !busy) onAnswer(text);
  };
  const keys = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "Escape") field.current?.blur();
    if (event.key !== "Enter") return;
    const mod = event.metaKey || event.ctrlKey;
    if (spec.type === "json" ? mod : !event.shiftKey) {
      event.preventDefault();
      if (!event.repeat) submit();
    }
  };
  const bounds = [
    spec.minimum != null && `at least ${spec.minimum}`,
    spec.maximum != null && `at most ${spec.maximum}`,
  ].filter(Boolean);
  const props = {
    ref: field,
    "aria-label": "Your answer",
    "aria-describedby": "gold-answer-hint",
    value: text,
    onChange: (e: { target: { value: string } }) => setText(e.target.value),
    onKeyDown: keys,
  };
  return (
    <form onSubmit={submit} className="grid gap-1.5">
      {spec.type === "number" ? (
        <Input {...props} inputMode="decimal" className="max-w-52" />
      ) : (
        <Textarea {...props} rows={spec.type === "json" ? 6 : 2} className="min-h-0" />
      )}
      <p id="gold-answer-hint" className="text-muted">
        {[HINT[spec.type], ...bounds, "Esc leaves the field"].filter(Boolean).join(" · ")}
      </p>
      <Button type="submit" variant="primary" className="justify-self-start" disabled={!filled || busy}>
        Save and next
      </Button>
    </form>
  );
}

export function AnswerControl({
  spec,
  current,
  busy,
  onAnswer,
}: {
  spec: Column["spec"];
  /** The label the row already has. */
  current: string | null;
  busy: boolean;
  onAnswer: (value: string) => void;
}) {
  const choices = choicesOf(spec);
  if (choices.length === 0) {
    return <Typed spec={spec} initial={current ?? ""} busy={busy} onAnswer={onAnswer} />;
  }
  return (
    <div role="group" aria-label="Your answer" className="flex flex-wrap gap-2">
      {choices.map((choice) => (
        <Button
          key={choice.value}
          aria-pressed={choice.value === current}
          disabled={busy}
          onClick={() => onAnswer(choice.value)}
          className="px-3 py-1.5 aria-pressed:border-accent aria-pressed:bg-accent-soft"
        >
          {choice.keys[0] && <Kbd>{choice.keys[0]}</Kbd>}
          {choice.label}
        </Button>
      ))}
    </div>
  );
}
