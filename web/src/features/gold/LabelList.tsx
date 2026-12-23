/** The rows already labelled, newest first; open one to change or remove it. */
import { cn } from "@/lib/cn";
import { formatCount } from "@/lib/format";
import type { GoldLabel } from "./data";

const SHOWN = 100;

export function LabelList({
  labels,
  current,
  onOpen,
}: {
  labels: GoldLabel[];
  current: number | null;
  onOpen: (row: number) => void;
}) {
  const newest = [...labels].sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  return (
    <section aria-label="Labelled rows" className="grid content-start gap-1">
      <h2 className="font-sans font-semibold">Labelled rows</h2>
      {newest.length === 0 && <p className="text-muted">None yet.</p>}
      <ul className="grid max-h-[60dvh] content-start gap-px overflow-auto">
        {newest.slice(0, SHOWN).map((label) => (
          <li key={label.row}>
            <button
              type="button"
              onClick={() => onOpen(label.row)}
              aria-current={label.row === current || undefined}
              className={cn(
                "flex w-full items-baseline gap-2 rounded-[5px] px-2 py-0.5 text-left hover:bg-panel",
                // The same full border as the rail's selected item (#86).
                label.row === current && "bg-panel shadow-[inset_0_0_0_1px_var(--accent)]",
              )}
            >
              <span className="whitespace-nowrap text-muted tabular-nums">
                row {formatCount(label.row + 1)}
              </span>
              {/* An agent's answer stays hidden: labelling is blind. */}
              {label.source === "agent" ? (
                <span className="text-attention">labelled by an agent</span>
              ) : (
                <span className="min-w-0 flex-1 truncate">{label.value}</span>
              )}
            </button>
          </li>
        ))}
      </ul>
      {newest.length > SHOWN && (
        <p className="text-muted">and {formatCount(newest.length - SHOWN)} more</p>
      )}
    </section>
  );
}
