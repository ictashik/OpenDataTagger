/** The editor's text fields, and their translation to and from a ColumnSpec (§8). */
import type { components } from "@/api/client";

export type Column = components["schemas"]["ColumnOut"];
export type ColumnIn = components["schemas"]["ColumnIn"];
export type AnswerType = components["schemas"]["AnswerType"];
export type Think = components["schemas"]["Think"];
export type Op = components["schemas"]["ConditionIn"]["op"];

export const TYPES: { value: AnswerType; label: string }[] = [
  { value: "text", label: "Text" },
  { value: "bool", label: "Yes or no" },
  { value: "category", label: "One of a list" },
  { value: "number", label: "Number" },
  { value: "json", label: "JSON (your own schema)" },
];

export const OPS: { value: Op; label: string; needsValue: boolean }[] = [
  { value: "==", label: "equals", needsValue: true },
  { value: "!=", label: "does not equal", needsValue: true },
  { value: "contains", label: "contains", needsValue: true },
  { value: "not_contains", label: "does not contain", needsValue: true },
  { value: "is_empty", label: "is empty", needsValue: false },
  { value: "is_not_empty", label: "is not empty", needsValue: false },
];

export interface Draft {
  name: string;
  prompt: string;
  type: AnswerType;
  /** One per line. */
  options: string;
  minimum: string;
  maximum: string;
  jsonSchema: string;
  contextMode: "default" | "none" | "chosen";
  context: string[];
  conditionOn: boolean;
  field: string;
  op: Op;
  value: string;
  fallback: string;
  sendContext: boolean;
  explain: boolean;
  think: Think;
  answerLimit: string;
  temperature: string;
}

export const EMPTY_DRAFT: Draft = {
  name: "",
  prompt: "",
  type: "text",
  options: "",
  minimum: "",
  maximum: "",
  jsonSchema: '{\n  "type": "object",\n  "properties": {},\n  "required": []\n}',
  contextMode: "default",
  context: [],
  conditionOn: false,
  field: "",
  op: "==",
  value: "",
  fallback: "N/A",
  sendContext: false,
  explain: true,
  think: "off",
  answerLimit: "",
  temperature: "0",
};

const text = (value: number | null | undefined) => (value == null ? "" : String(value));

export function draftFrom(spec: Column["spec"]): Draft {
  const condition = spec.condition;
  return {
    name: spec.name,
    prompt: spec.prompt,
    type: spec.type,
    options: spec.options.join("\n"),
    minimum: text(spec.minimum),
    maximum: text(spec.maximum),
    jsonSchema: spec.json_schema
      ? JSON.stringify(spec.json_schema, null, 2)
      : EMPTY_DRAFT.jsonSchema,
    contextMode: spec.context === null ? "default" : spec.context.length ? "chosen" : "none",
    context: spec.context ?? [],
    conditionOn: condition !== null,
    field: condition?.field ?? "",
    op: (condition?.op as Op) ?? "==",
    value: condition?.value ?? "",
    fallback: condition?.default ?? "N/A",
    sendContext: condition?.send_context ?? false,
    explain: spec.explain,
    think: spec.think,
    answerLimit: text(spec.max_tokens),
    temperature: String(spec.temperature),
  };
}

export type Errors = Partial<Record<keyof Draft, string>>;

function number(value: string): number | null | undefined {
  if (!value.trim()) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : undefined;
}

/**
 * `spec` is set only when nothing is wrong. The server checks again.
 * `optionsLookedUp`: the column takes its options from reference files (§23),
 * so it lists none.
 */
export function toSpec(
  draft: Draft,
  optionsLookedUp = false,
): { spec?: Omit<ColumnIn, "position" | "extra">; errors: Errors } {
  const errors: Errors = {};
  const name = draft.name.trim();
  if (!name) errors.name = "Give the column a name.";
  if (!draft.prompt.trim()) errors.prompt = "Say what the model should answer.";

  const options = draft.options
    .split("\n")
    .map((option) => option.trim())
    .filter(Boolean);
  if (draft.type === "category") {
    if (options.length === 0 && !optionsLookedUp) errors.options = "List at least one option.";
    else if (new Set(options).size !== options.length) errors.options = "Two options are the same.";
  }

  const minimum = draft.type === "number" ? number(draft.minimum) : null;
  const maximum = draft.type === "number" ? number(draft.maximum) : null;
  if (minimum === undefined) errors.minimum = "Not a number.";
  if (maximum === undefined) errors.maximum = "Not a number.";
  if (minimum != null && maximum != null && minimum > maximum) {
    errors.maximum = "Maximum is below minimum.";
  }

  let schema: Record<string, unknown> | null = null;
  if (draft.type === "json") {
    try {
      const parsed: unknown = JSON.parse(draft.jsonSchema);
      if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) throw new Error();
      schema = parsed as Record<string, unknown>;
    } catch {
      errors.jsonSchema = "This is not a JSON object.";
    }
  }

  if (draft.conditionOn && !draft.field) errors.field = "Choose the column to look at.";

  const answerLimit = number(draft.answerLimit);
  if (answerLimit === undefined || (answerLimit !== null && !(Number.isInteger(answerLimit) && answerLimit >= 1))) {
    errors.answerLimit = "A whole number of 1 or more.";
  }
  const temperature = number(draft.temperature) ?? 0;
  if (number(draft.temperature) === undefined || temperature < 0 || temperature > 2) {
    errors.temperature = "Between 0 and 2.";
  }

  if (Object.keys(errors).length > 0) return { errors };
  return {
    errors,
    spec: {
      name,
      prompt: draft.prompt,
      type: draft.type,
      options: draft.type === "category" ? options : [],
      minimum: minimum ?? null,
      maximum: maximum ?? null,
      json_schema: schema,
      context:
        draft.contextMode === "default" ? null : draft.contextMode === "none" ? [] : draft.context,
      condition: draft.conditionOn
        ? {
            field: draft.field,
            op: draft.op,
            value: OPS.find((op) => op.value === draft.op)?.needsValue ? draft.value : "",
            default: draft.fallback,
            send_context: draft.sendContext,
          }
        : null,
      explain: draft.explain,
      think: draft.think,
      max_tokens: answerLimit ?? null,
      temperature,
    },
  };
}
