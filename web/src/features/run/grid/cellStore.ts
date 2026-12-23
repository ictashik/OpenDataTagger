/**
 * The cells a run screen holds: blocks of rows, loaded from `/cells` as they
 * come into view and kept current by the event stream. A cell is only replaced
 * by one with the same or a higher `seq`, so a slow response never overwrites a
 * newer event.
 *
 * Row maps are immutable: a row that changed is a new object, so a memoised grid
 * row re-renders only when its own cells changed.
 */
import type { components } from "@/api/client";

export type CellView = components["schemas"]["CellView"];
export type RowCells = ReadonlyMap<string, CellView>;

export const BLOCK_ROWS = 100;
/** About 6,000 rows stay in memory; the rest is fetched again when needed. */
const MAX_BLOCKS = 60;

export const blockOf = (rowIdx: number) => Math.floor(rowIdx / BLOCK_ROWS);

interface Block {
  rows: Map<number, RowCells>;
  ready: boolean;
  error: unknown;
  loading: Promise<void> | null;
  /** Asked for again while a load was on its way. */
  again: boolean;
}

export class CellStore {
  private readonly blocks = new Map<number, Block>();
  private readonly listeners = new Set<() => void>();
  private version = 0;
  private columns: readonly string[] = [];
  private pinned: number | null = null;

  constructor(
    private readonly fetchRows: (from: number, to: number) => Promise<CellView[]>,
    private readonly maxBlocks = MAX_BLOCKS,
  ) {}

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getVersion = (): number => this.version;

  /** The run's output columns, in the order the server materialised them. */
  columnIds(): readonly string[] {
    return this.columns;
  }

  row(rowIdx: number): RowCells | undefined {
    return this.blocks.get(blockOf(rowIdx))?.rows.get(rowIdx);
  }

  cell(rowIdx: number, columnId: string): CellView | undefined {
    return this.row(rowIdx)?.get(columnId);
  }

  isReady(block: number): boolean {
    return this.blocks.get(block)?.ready ?? false;
  }

  /** The error of the first block that could not be loaded. */
  error(): unknown {
    for (const block of this.blocks.values()) if (block.error) return block.error;
    return null;
  }

  /** The highest `seq` held: where the event stream starts from. */
  maxSeq(): number {
    let max = 0;
    for (const block of this.blocks.values())
      for (const row of block.rows.values())
        for (const cell of row.values()) if (cell.seq > max) max = cell.seq;
    return max;
  }

  /** The block of this row is never dropped (the selected row). */
  pin(rowIdx: number | null): void {
    this.pinned = rowIdx === null ? null : blockOf(rowIdx);
  }

  /** Loads a block unless it is held already. */
  load(block: number): Promise<void> {
    const held = this.blocks.get(block);
    if (held) {
      this.blocks.delete(block); // the most recently wanted goes last
      this.blocks.set(block, held);
      return held.loading ?? Promise.resolve();
    }
    const entry: Block = { rows: new Map(), ready: false, error: null, loading: null, again: false };
    this.blocks.set(block, entry);
    this.evict();
    return this.fetch(block, entry);
  }

  /** Asks the server again, keeping what is shown until it answers. */
  reload(blocks: Iterable<number> = this.blocks.keys()): void {
    for (const block of [...blocks]) {
      const entry = this.blocks.get(block);
      if (!entry) continue;
      if (entry.loading) entry.again = true;
      else void this.fetch(block, entry);
    }
  }

  retryFailed(): void {
    this.reload([...this.blocks].filter(([, block]) => block.error).map(([index]) => index));
  }

  /** Cells from the event stream, or from the answer to an action. */
  apply(cells: readonly CellView[]): void {
    if (this.merge(cells)) this.changed();
  }

  private fetch(block: number, entry: Block): Promise<void> {
    const from = block * BLOCK_ROWS;
    const current = () => this.blocks.get(block) === entry;
    entry.loading = this.fetchRows(from, from + BLOCK_ROWS - 1)
      .then(
        (cells) => {
          if (!current()) return;
          entry.ready = true;
          entry.error = null;
          this.noteColumns(cells);
          this.merge(cells);
          this.changed();
        },
        (error: unknown) => {
          if (!current()) return;
          entry.error = error;
          this.changed();
        },
      )
      .finally(() => {
        entry.loading = null;
        if (entry.again && current()) {
          entry.again = false;
          void this.fetch(block, entry);
        }
      });
    return entry.loading;
  }

  private merge(cells: readonly CellView[]): boolean {
    const copied = new Map<number, Map<string, CellView>>();
    for (const cell of cells) {
      const block = this.blocks.get(blockOf(cell.row_idx));
      if (!block) continue;
      let row = copied.get(cell.row_idx);
      const held = (row ?? block.rows.get(cell.row_idx))?.get(cell.column_id);
      if (held && held.seq > cell.seq) continue;
      if (!row) {
        row = new Map(block.rows.get(cell.row_idx));
        copied.set(cell.row_idx, row);
        block.rows.set(cell.row_idx, row);
      }
      row.set(cell.column_id, cell);
    }
    return copied.size > 0;
  }

  private noteColumns(cells: readonly CellView[]): void {
    const unknown: string[] = [];
    for (const { column_id } of cells)
      if (!this.columns.includes(column_id) && !unknown.includes(column_id)) unknown.push(column_id);
    if (unknown.length) this.columns = [...this.columns, ...unknown];
  }

  private evict(): void {
    for (const [index, block] of this.blocks) {
      if (this.blocks.size <= this.maxBlocks) return;
      if (index !== this.pinned && !block.loading) this.blocks.delete(index);
    }
  }

  private changed(): void {
    this.version += 1;
    this.listeners.forEach((listener) => listener());
  }
}
