import { memo } from "react";
import { TONE_TEXT } from "@/components/tone";
import { Picture } from "@/features/images/Picture";
import { cn } from "@/lib/cn";
import type { Activity } from "./activity";
import { describeCell } from "./cellDisplay";
import { CellLight } from "./CellLight";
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

function OutputCell({ cell, image }: { cell: CellView | undefined; image?: boolean }) {
  if (!cell) return <span className="text-muted">…</span>;
  const { text, note, tone, picture } = describeCell(cell, image);
  return (
    <>
      {picture ? (
        <Picture src={picture} alt={text} className="h-12 w-20 shrink-0 object-contain" />
      ) : (
        <span className={cn("truncate", tone && TONE_TEXT[tone])}>{text}</span>
      )}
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
  height = ROW_HEIGHT,
  activity,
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
  height?: number;
  activity: Activity;
}) {
  // Text sits in the middle of the row, less the border under it.
  const line = `${height - 1}px`;
  return (
    <div
      role="row"
      aria-rowindex={position + 2}
      className="absolute left-0 flex border-b border-line"
      style={{ top, height }}
    >
      <div
        role="rowheader"
        className="sticky left-0 z-10 shrink-0 border-r border-line bg-bg px-2 text-right text-muted"
        style={{ width: ROWNUM_WIDTH, lineHeight: line }}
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
              className="shrink-0 truncate border-r border-line px-2"
              style={{ width: column.width, lineHeight: line }}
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
            title={column.image ? undefined : (cell?.effective_value ?? undefined)}
            onClick={() => onSelect(rowIdx, column.id)}
            className={cn(
              "relative isolate flex shrink-0 cursor-pointer items-center justify-between gap-2 overflow-hidden border-r border-line px-2",
              tint(cell),
              selected && "outline-2 -outline-offset-2 outline-accent outline-solid",
            )}
            style={{ width: column.width }}
          >
            {cell && <CellLight cell={cell} activity={activity} />}
            <OutputCell cell={cell} image={column.image} />
          </div>
        );
      })}
      <div aria-hidden style={{ width: after }} />
    </div>
  );
});
