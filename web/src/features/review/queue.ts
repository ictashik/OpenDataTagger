/**
 * The review queue: which answers of a run want a person, found block by block
 * so a large run is not read whole.
 */
import type { CellStore, CellView } from "@/features/run/grid/cellStore";
import type { RowFilter, RunSummary } from "@/features/run/grid/queries";

export type ReviewMode = "flagged" | "failed" | "all";

export const MODES: { id: ReviewMode; label: string }[] = [
  { id: "flagged", label: "Flagged" },
  { id: "failed", label: "Failed" },
  { id: "all", label: "Unreviewed answers" },
];

export interface Item {
  rowIdx: number;
  columnId: string;
}

export function defaultMode(run: Pick<RunSummary, "needs_review" | "counts">): ReviewMode {
  if (run.needs_review > 0) return "flagged";
  return run.counts.failed > 0 ? "failed" : "all";
}

export const rowFilter = (mode: ReviewMode): RowFilter => mode;

export function wants(mode: ReviewMode, cell: CellView): boolean {
  if (cell.review) return false;
  if (mode === "flagged") return cell.flag !== null;
  if (mode === "failed") return cell.status === "failed";
  return cell.status === "done" || cell.status === "skipped";
}

/** The items of some loaded rows, row by row, in column order. */
export function itemsOf(store: CellStore, rows: readonly number[], mode: ReviewMode): Item[] {
  return rows.flatMap((rowIdx) =>
    store.columnIds().flatMap((columnId) => {
      const cell = store.cell(rowIdx, columnId);
      return cell && wants(mode, cell) ? [{ rowIdx, columnId }] : [];
    }),
  );
}

/** True when work has not reached these rows: nothing answered and nothing failed. */
export function untouched(store: CellStore, rows: readonly number[]): boolean {
  return rows.every((rowIdx) =>
    [...(store.row(rowIdx)?.values() ?? [])].every(
      (cell) => cell.status === "pending" || cell.status === "cancelled",
    ),
  );
}
