/**
 * The graph's wires (DESIGN §24): a wire is a column's context or its
 * condition's field, and adding or removing one is an edit of that column.
 * Pure: what the server said goes in, what to PATCH comes out.
 */
import type { components } from "@/api/client";
import { OPS } from "@/features/columns/form";

export type Graph = components["schemas"]["GraphOut"];
export type GraphColumn = components["schemas"]["GraphColumn"];
type Condition = components["schemas"]["ConditionIn"];

export type Kind = "context" | "condition";

export interface Wire {
  kind: Kind;
  /** The column the wire carries, by name. */
  name: string;
  /** The id of the column it goes into. */
  target: string;
}

/** Where a name comes from: an output column, or a column of the data. */
export type Source = { column: string } | { input: number };

export interface Change {
  columnId: string;
  body: { context?: string[] | null; condition?: Condition | null };
}

/** An output column shadows a data column of the same name, as in a run. A
 * condition may name a later column, which has no value yet. */
export function sourceOf(graph: Graph, target: string, name: string): Source | null {
  const index = graph.columns.findIndex((c) => c.id === target);
  const earlier = graph.columns.slice(0, index).find((c) => c.name === name);
  if (earlier) return { column: earlier.id };
  const input = graph.inputs.indexOf(name);
  if (input >= 0) return { input };
  const later = graph.columns.slice(index + 1).find((c) => c.name === name);
  return later ? { column: later.id } : null;
}

export function wiresOf(graph: Graph): Wire[] {
  return graph.columns.flatMap((column) => [
    ...column.context.map((name): Wire => ({ kind: "context", name, target: column.id })),
    ...(column.condition
      ? [{ kind: "condition", name: column.condition.field, target: column.id } satisfies Wire]
      : []),
  ]);
}

/** Every column the one at `index` can be given: the data's, then earlier outputs. */
function available(graph: Graph, index: number): string[] {
  return [...new Set([...graph.inputs, ...graph.columns.slice(0, index).map((c) => c.name)])];
}

/** The name `from` carries, if a wire may run from it into `target`: wires go
 * from the data or an earlier column to a later one. */
export function nameFor(graph: Graph, from: Source, target: string): string | null {
  const index = graph.columns.findIndex((c) => c.id === target);
  if (index < 0) return null;
  if ("input" in from) {
    const name = graph.inputs[from.input];
    // An earlier output of the same name is what the name means.
    return name && !graph.columns.slice(0, index).some((c) => c.name === name) ? name : null;
  }
  const source = graph.columns.findIndex((c) => c.id === from.column);
  return source >= 0 && source < index ? graph.columns[source]!.name : null;
}

const same = (a: string[], b: string[]) => a.length === b.length && b.every((n) => a.includes(n));

/** What to save for a chosen set: nothing, the default, or the list. */
function contextSetting(column: GraphColumn, names: string[]): string[] | null {
  if (names.length === 0) return [];
  return same(names, column.default_context) ? null : names;
}

/** Null when the wire is already there or may not be drawn. */
export function connect(graph: Graph, from: Source, target: string, kind: Kind): Change | null {
  const index = graph.columns.findIndex((c) => c.id === target);
  const column = graph.columns[index];
  const name = nameFor(graph, from, target);
  if (!column || name === null) return null;
  if (kind === "condition") {
    if (column.condition?.field === name) return null;
    const condition = column.condition
      ? { ...(column.condition as Condition), field: name }
      : // "has a value" skips no row that has one; the editor narrows it.
        { field: name, op: "is_not_empty" as const, value: "", default: "N/A", send_context: false };
    return { columnId: target, body: { condition } };
  }
  if (column.context.includes(name)) return null;
  const names = available(graph, index).filter((n) => n === name || column.context.includes(n));
  return { columnId: target, body: { context: contextSetting(column, names) } };
}

/** One change per column, however many of its wires are cut at once. */
export function disconnect(graph: Graph, wires: Wire[]): Change[] {
  return graph.columns.flatMap((column) => {
    const cut = wires.filter((wire) => wire.target === column.id);
    if (cut.length === 0) return [];
    const body: Change["body"] = {};
    const names = cut.filter((w) => w.kind === "context").map((w) => w.name);
    if (names.length > 0) {
      body.context = contextSetting(
        column,
        column.context.filter((n) => !names.includes(n)),
      );
    }
    if (cut.some((w) => w.kind === "condition")) body.condition = null;
    return [{ columnId: column.id, body }];
  });
}

/** What `context: setting` gives the column at `index` (§7). */
function resolve(graph: Graph, index: number, setting: string[] | null): string[] {
  const fallback = graph.columns[index]!.default_context;
  if (setting === null) return fallback;
  if (setting.length === 0) return [];
  const found = available(graph, index).filter((n) => setting.includes(n));
  return found.length > 0 ? found : fallback;
}

/** The graph as it will be once the change is saved, to show without waiting. */
export function apply(graph: Graph, { columnId, body }: Change): Graph {
  return {
    ...graph,
    columns: graph.columns.map((column, index) => {
      if (column.id !== columnId) return column;
      const next = { ...column };
      if (body.context !== undefined) {
        next.context_setting = body.context;
        next.context = resolve(graph, index, body.context);
      }
      if (body.condition !== undefined) next.condition = body.condition;
      return next;
    }),
  };
}

/** The change that puts back what `change` is about to replace. */
export function inverse(graph: Graph, { columnId, body }: Change): Change {
  const column = graph.columns.find((c) => c.id === columnId)!;
  const back: Change["body"] = {};
  if (body.context !== undefined) back.context = column.context_setting;
  if (body.condition !== undefined) back.condition = column.condition as Condition | null;
  return { columnId, body: back };
}

export function conditionText(condition: NonNullable<GraphColumn["condition"]>): string {
  const op = OPS.find((o) => o.value === condition.op);
  return [
    condition.field,
    op?.label ?? condition.op,
    op?.needsValue ? `“${condition.value}”` : "",
  ]
    .filter(Boolean)
    .join(" ");
}

/** A change in words, for the line that says it was saved. */
export function describe(graph: Graph, { columnId, body }: Change): string {
  const column = graph.columns.find((c) => c.id === columnId)!;
  const after = apply(graph, { columnId, body }).columns.find((c) => c.id === columnId)!;
  const said: string[] = [];
  if (body.context !== undefined) {
    const added = after.context.filter((n) => !column.context.includes(n));
    const removed = column.context.filter((n) => !after.context.includes(n));
    if (added.length) said.push(`is now given ${added.join(", ")}`);
    if (removed.length) said.push(`is no longer given ${removed.join(", ")}`);
  }
  if (body.condition !== undefined) {
    said.push(
      after.condition
        ? `now only runs when ${conditionText(after.condition)}`
        : "no longer has a condition",
    );
  }
  return `${column.name} ${said.join(" and ") || "is unchanged"}.`;
}
