export const ROW_HEIGHT = 28;
/** A run with an image column: tall enough to see what a picture shows. */
export const IMAGE_ROW_HEIGHT = 56;
export const HEADER_HEIGHT = 28;
export const ROWNUM_WIDTH = 64;
export const INPUT_WIDTH = 160;
export const OUTPUT_WIDTH = 190;

export const cellDomId = (rowIdx: number, columnId: string) => `cell-${rowIdx}-${columnId}`;

/** The first position in an ascending list holding `value` or more. */
export function lowerBound(sorted: readonly number[], value: number): number {
  let from = 0;
  let to = sorted.length;
  while (from < to) {
    const middle = (from + to) >> 1;
    if (sorted[middle] < value) from = middle + 1;
    else to = middle;
  }
  return from;
}
