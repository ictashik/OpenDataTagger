/**
 * Where the grid should be to keep the work in view, and the spring that takes
 * it there. Numbers in, numbers out.
 */
import type { Spot } from "./activity";
import { HEADER_HEIGHT, lowerBound, ROWNUM_WIDTH } from "./layout";

export interface Position {
  top: number;
  left: number;
}

export interface Sheet {
  /** The row numbers shown, ascending. */
  rows: readonly number[];
  rowHeight: number;
  columns: readonly { id: string; kind: "input" | "output" }[];
  widths: readonly number[];
  /** The scroller's inner size. */
  height: number;
  width: number;
  /** Rows finish too fast to be followed sideways (`isQuick`). */
  quick?: boolean;
}

/** How far down the rows the work sits: the answers above it are the news. */
const LINE = 0.6;
/** A step back this small is a retry or a straggler, not the work moving. */
const STEADY_ROWS = 3;
/** Shows a sliver of the column before the one followed. */
const LEAD = 48;
/** Under this a row, following the work sideways only sways the view. */
const QUICK_ROW_MS = 1_500;
/** Over this a row, it is followed again. Between the two, nothing changes. */
const CALM_ROW_MS = 2_500;

export function isQuick(cellsPerMin: number, answers: number, was: boolean): boolean {
  if (cellsPerMin <= 0) return was;
  const rowMs = (answers * 60_000) / cellsPerMin;
  return rowMs < (was ? CALM_ROW_MS : QUICK_ROW_MS);
}

const clamp = (value: number, max: number) => Math.min(Math.max(0, max), Math.max(0, value));

/** The position that shows `spots`; `from` itself wherever it already does. */
export function aim(spots: readonly Spot[], sheet: Sheet, from: Position): Position {
  const { rows, rowHeight, columns, widths } = sheet;
  const found = spots.flatMap((spot) => {
    const row = lowerBound(rows, spot.rowIdx);
    if (rows[row] !== spot.rowIdx) return [];
    return [{ row, column: columns.findIndex((column) => column.id === spot.columnId) }];
  });
  if (!found.length) return from;
  found.sort((a, b) => a.row - b.row || a.column - b.column);
  // The middle one: a lone retry far above does not drag the view back.
  const { row, column: at } = found[found.length >> 1];
  const outputs = columns.flatMap((column, i) => (column.kind === "output" ? [i] : []));

  const body = sheet.height - HEADER_HEIGHT;
  const maxTop = rows.length * rowHeight - body;
  // Part of the way down the row as its answers fill, so the view glides.
  const part = outputs.length ? Math.max(0, at - outputs[0]) / outputs.length : 0;
  let top = clamp((row + part) * rowHeight - body * LINE, maxTop);
  if (top < from.top && from.top - top <= STEADY_ROWS * rowHeight) top = clamp(from.top, maxTop);

  const starts: number[] = [];
  let total = 0;
  for (const width of widths) {
    starts.push(total);
    total += width;
  }
  const view = sheet.width - ROWNUM_WIDTH;
  const maxLeft = total - view;
  const seen = (first: number, last: number) =>
    starts[first] >= from.left - 1 && starts[last] + widths[last] <= from.left + view + 1;
  let left = from.left;
  if (outputs.length) {
    const first = outputs[0];
    const last = outputs[outputs.length - 1];
    if (starts[last] + widths[last] - starts[first] <= view) {
      // Every answer fits: show them all, with as much of the input as there is room for.
      if (!seen(first, last)) left = clamp(starts[last] + widths[last] - view, maxLeft);
    } else if (sheet.quick) {
      left = clamp(starts[first] - LEAD, maxLeft);
    } else {
      const here = found.filter((f) => f.row === row && f.column >= 0).map((f) => f.column);
      if (here.length && !here.some((column) => seen(column, column)))
        left = clamp(starts[here[0]] - LEAD, maxLeft);
    }
  }
  return { top, left };
}

export interface Motion {
  position: number;
  velocity: number;
}

/**
 * One step of a critically damped spring, exact for any length of step. It
 * never passes its target: a target that moved closer stops the motion there.
 */
export function spring(
  { position, velocity }: Motion,
  target: number,
  stiffness: number,
  seconds: number,
): Motion {
  const offset = position - target;
  const drive = velocity + stiffness * offset;
  const decay = Math.exp(-stiffness * seconds);
  const next = (offset + drive * seconds) * decay;
  const speed = (velocity - stiffness * drive * seconds) * decay;
  if (next * offset < 0 || (Math.abs(next) < 0.5 && Math.abs(speed) < 8))
    return { position: target, velocity: 0 };
  return { position: target + next, velocity: speed };
}

/** A glide over thousands of rows shows nothing: most of a long way is jumped. */
export function near(position: number, target: number, reach: number): number {
  if (Math.abs(target - position) <= 2 * reach) return position;
  return target - Math.sign(target - position) * reach;
}
