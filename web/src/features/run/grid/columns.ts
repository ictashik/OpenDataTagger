import type { ColumnOut } from "./queries";

export interface GridColumn {
  kind: "input" | "output";
  /** The column id of an output, the name of an input. */
  id: string;
  name: string;
  /** "yes/no", "4 options", … for outputs. */
  type?: string;
}

export function typeLabel(column: ColumnOut): string {
  const { type, options } = column.spec;
  if (type === "bool") return "yes/no";
  if (type === "category") return `${options.length} options`;
  return type;
}

/**
 * Inputs, then outputs. `ids` are the run's own columns; the names come from the
 * project, which no longer lists a column that was removed since the run began.
 */
export function gridColumns(
  inputs: readonly string[],
  ids: readonly string[],
  outputs: readonly ColumnOut[],
): GridColumn[] {
  const byId = new Map(outputs.map((column) => [column.id, column]));
  return [
    ...inputs.map((name): GridColumn => ({ kind: "input", id: name, name })),
    ...ids.map((id): GridColumn => {
      const column = byId.get(id);
      return {
        kind: "output",
        id,
        name: column?.name ?? "removed column",
        type: column && typeLabel(column),
      };
    }),
  ];
}
