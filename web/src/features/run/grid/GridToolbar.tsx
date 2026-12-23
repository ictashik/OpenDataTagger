import { useState, type FormEvent, type Ref } from "react";
import { cn } from "@/lib/cn";
import { formatCount } from "@/lib/format";
import type { RowFilter, RunSummary } from "./queries";

export const FILTERS: { id: RowFilter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "failed", label: "Failed" },
  { id: "blocked", label: "Blocked" },
  { id: "flagged", label: "Flagged" },
];

function countOf(filter: RowFilter, run: RunSummary): number {
  if (filter === "failed") return run.counts.failed;
  if (filter === "blocked") return run.counts.blocked;
  if (filter === "flagged") return run.needs_review;
  return 0;
}

export function GridToolbar({
  run,
  filter,
  onFilter,
  onGoToRow,
  rows,
  activeRef,
}: {
  run: RunSummary;
  filter: RowFilter;
  onFilter: (filter: RowFilter) => void;
  onGoToRow: (row: number) => void;
  /** Rows shown, once known. */
  rows: number | undefined;
  /** The pressed filter button: where `/` puts the focus. */
  activeRef: Ref<HTMLButtonElement>;
}) {
  const [target, setTarget] = useState("");
  const go = (event: FormEvent) => {
    event.preventDefault();
    const row = Number(target);
    if (Number.isInteger(row) && row > 0) onGoToRow(row);
  };
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-2 py-1">
      <div role="group" aria-label="Show rows" className="flex gap-1">
        {FILTERS.map(({ id, label }) => (
          <button
            key={id}
            type="button"
            ref={filter === id ? activeRef : undefined}
            aria-pressed={filter === id}
            onClick={() => onFilter(id)}
            className={cn(
              "rounded-md border px-2 py-0.5 text-[11px]",
              filter === id ? "border-accent text-ink" : "border-line text-muted hover:text-ink",
            )}
          >
            {label}
            {countOf(id, run) > 0 && (
              <span className={cn("ml-1", id === "failed" ? "text-failed" : "text-attention")}>
                {formatCount(countOf(id, run))}
              </span>
            )}
          </button>
        ))}
      </div>
      <form onSubmit={go}>
        <label className="flex items-center gap-1.5 text-[11px] text-muted">
          Go to row
          <input
            type="number"
            min={1}
            value={target}
            onChange={(event) => setTarget(event.target.value)}
            className="w-20 rounded-md border border-line bg-panel px-1.5 py-0.5 text-ink"
          />
        </label>
      </form>
      {rows !== undefined && (
        <span className="ml-auto text-[11px] text-muted" aria-live="polite">
          {formatCount(rows)} {rows === 1 ? "row" : "rows"}
        </span>
      )}
    </div>
  );
}
