import { memo } from "react";
import { TONE_TEXT } from "@/components/tone";
import { cn } from "@/lib/cn";
import { describeCell } from "./cellDisplay";
import type { CellView, RowCells } from "./cellStore";
import type { GridColumn } from "./columns";
import { cellDomId, ROW_HEIGHT, ROWNUM_WIDTH } from "./layout";

export interface PlacedColumn extends GridColumn {
  index: number;
  width: number;
}

const TINT = {
  failed: "bg-failed-soft",
  attention: "bg-attention-soft",
  working: "shadow-[inset_0_0_0_1px_var(--working)]",
  ok: "",
  muted: "",
} as const;

function OutputCell({ cell }: { cell: CellView | undefined }) {
  if (!cell) return <span className="text-muted">…</span>;
  const { text, note, tone } = describeCell(cell);
  return (
    <>
      <span className={cn("truncate", tone && TONE_TEXT[tone])}>{text}</span>
      {/* A space for screen readers; flex drops it on screen. */}{" "}
      {note && <small className="shrink-0 truncate text-[10px] text-muted">{note}</small>}
    </>
  );
}

function tint(cell: CellView | undefined): string {
  const tone = cell && describeCell(cell).tone;
  return tone ? TINT[tone] : "";
}

export const GridRow = memo(function GridRow({
  position,
  rowIdx,
  top,
  columns,
  before,
  after,
  cells,
  inputs,
  selectedColumn,
  onSelect,
}: {
  /** Where the row is in the shown list, from 0. */
  position: number;
  rowIdx: number;
  top: number;
  columns: readonly PlacedColumn[];
  /** Width of the columns left and right of those drawn. */
  before: number;
  after: number;
  cells: RowCells | undefined;
  inputs: Record<string, string> | undefined;
  selectedColumn: string | null;
  onSelect: (rowIdx: number, columnId: string) => void;
}) {
  return (
    <div
      role="row"
      aria-rowindex={position + 2}
      className="absolute left-0 flex border-b border-line"
      style={{ top, height: ROW_HEIGHT }}
    >
      <div
        role="rowheader"
        className="sticky left-0 z-10 shrink-0 border-r border-line bg-bg px-2 text-right leading-[27px] text-muted"
        style={{ width: ROWNUM_WIDTH }}
      >
        {rowIdx + 1}
      </div>
      <div aria-hidden style={{ width: before }} />
      {columns.map((column) => {
        if (column.kind === "input") {
          const value = inputs?.[column.name];
          return (
            <div
              key={column.id}
              role="gridcell"
              aria-colindex={column.index + 2}
              title={value}
              className="shrink-0 truncate border-r border-line px-2 leading-[27px]"
              style={{ width: column.width }}
            >
              {value ?? <span className="text-muted">…</span>}
            </div>
          );
        }
        const cell = cells?.get(column.id);
        const selected = selectedColumn === column.id;
        return (
          // The grid moves with J K H L (RunGrid); a click is the pointer's way.
          // eslint-disable-next-line jsx-a11y/click-events-have-key-events
          <div
            key={column.id}
            id={cellDomId(rowIdx, column.id)}
            role="gridcell"
            tabIndex={-1}
            aria-colindex={column.index + 2}
            aria-selected={selected}
            title={cell?.effective_value ?? undefined}
            onClick={() => onSelect(rowIdx, column.id)}
            className={cn(
              "flex shrink-0 cursor-pointer items-center justify-between gap-2 border-r border-line px-2",
              tint(cell),
              selected && "outline-2 -outline-offset-2 outline-accent outline-solid",
            )}
            style={{ width: column.width }}
          >
            <OutputCell cell={cell} />
          </div>
        );
      })}
      <div aria-hidden style={{ width: after }} />
    </div>
  );
});
