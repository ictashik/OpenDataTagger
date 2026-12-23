/** Which control fits a column's answers. */
import type { ColumnOut } from "../grid/queries";

export type Editor =
  | { kind: "choice"; options: string[] }
  | { kind: "number"; minimum?: number; maximum?: number }
  | { kind: "json" }
  | { kind: "text" };

/**
 * `schema` is the answer schema of the run's frozen column (§7), so a column
 * edited since the run started still offers the choices this run allows. The
 * column as it is now only fills in what the schema does not say.
 */
export function editorFor(
  schema: Record<string, unknown> | undefined,
  spec: ColumnOut["spec"] | undefined,
): Editor {
  const properties = schema?.properties as Record<string, unknown> | undefined;
  const answer = properties?.answer as { type?: unknown; enum?: unknown } | undefined;
  if (spec?.type === "json") return { kind: "json" };
  if (Array.isArray(answer?.enum) && answer.enum.every((option) => typeof option === "string"))
    return { kind: "choice", options: answer.enum as string[] };
  const type = answer?.type ?? (spec?.type === "number" ? "number" : "string");
  if (type === "number")
    return {
      kind: "number",
      minimum: spec?.minimum ?? undefined,
      maximum: spec?.maximum ?? undefined,
    };
  return type === "string" ? { kind: "text" } : { kind: "json" };
}
