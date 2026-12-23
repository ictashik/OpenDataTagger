import { isImageSpec } from "@/features/images/spec";
import type { ColumnSpec, RunColumns } from "./queries";

export interface GridColumn {
  kind: "input" | "output";
  /** The column id of an output, the name of an input. */
  id: string;
  name: string;
  /** "yes/no", "4 options", … for outputs. */
  type?: string;
  /** An output whose values are pictures. */
  image?: boolean;
}

export function typeLabel(spec: ColumnSpec): string {
  const { type, options } = spec;
  if (isImageSpec(spec)) return "image";
  if (type === "bool") return "yes/no";
  if (type === "category") return `${options.length} options`;
  return type;
}

/** Inputs, then outputs, as the run has them. */
export function gridColumns(run: RunColumns | undefined): GridColumn[] {
  if (!run) return [];
  return [
    ...run.inputs.map((name): GridColumn => ({ kind: "input", id: name, name })),
    ...run.outputs.map(
      ({ id, spec }): GridColumn => ({
        kind: "output",
        id,
        name: spec.name,
        type: typeLabel(spec),
        ...(isImageSpec(spec) && { image: true }),
      }),
    ),
  ];
}
