/**
 * Where the run is working and how fast, worked out from the cells the screen
 * is sent anyway: the event stream's changes and the loaded blocks. It asks the
 * server for nothing.
 */
import type { CellView } from "./cellStore";

export interface Spot {
  rowIdx: number;
  columnId: string;
}

/** A cell with a call on its way. */
export interface Working extends Spot {
  /** `performance.now()` when the screen first saw it. */
  since: number;
  /** How long the call before it took; null when no call has been seen. */
  expectedMs: number | null;
}

export interface Answered extends Spot {
  at: number;
  elapsedMs: number;
}

interface Speed {
  seq: number;
  ms: number;
}

/** An answer counts as just given for this long. */
export const FRESH_MS = 2_500;
/** Cells whose newest `seq` is remembered, so a slow block never revives one. */
const REMEMBERED = 5_000;

export class Activity {
  private readonly inFlight = new Map<number, Working>();
  private readonly fresh = new Map<number, Answered>();
  private readonly seqs = new Map<number, number>();
  private readonly columns = new Map<string, Speed>();
  private last: Speed | null = null;
  /** A running mean of the calls seen, for the pace of the whole run. */
  private meanMs: number | null = null;
  private latest: Spot | null = null;
  private readonly listeners = new Set<() => void>();
  private version = 0;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getVersion = (): number => this.version;

  /** `live`: the cells are changes from the stream, not a block being loaded. */
  note(cells: readonly CellView[], live: boolean, now = performance.now()): void {
    let changed = false;
    const started: CellView[] = [];
    for (const [id, answer] of this.fresh) if (now - answer.at > FRESH_MS) this.fresh.delete(id);
    for (const cell of cells) {
      const seen = this.seqs.get(cell.id);
      if (seen !== undefined && seen >= cell.seq) continue;
      this.remember(cell.id, cell.seq);
      if (cell.status === "leased") {
        started.push(cell);
        continue;
      }
      if (this.inFlight.delete(cell.id)) changed = true;
      // A review also moves `seq`, but it is not a call that just ended.
      if (cell.status !== "done" || cell.review || !cell.elapsed_ms) continue;
      const speed = { seq: cell.seq, ms: cell.elapsed_ms };
      this.meanMs = this.meanMs === null ? speed.ms : this.meanMs + (speed.ms - this.meanMs) / 5;
      if (!this.last || cell.seq > this.last.seq) {
        this.last = speed;
        changed = true;
      }
      const column = this.columns.get(cell.column_id);
      if (!column || cell.seq > column.seq) this.columns.set(cell.column_id, speed);
      if (live) {
        const spot = { rowIdx: cell.row_idx, columnId: cell.column_id };
        this.fresh.set(cell.id, { ...spot, at: now, elapsedMs: cell.elapsed_ms });
        this.latest = spot;
        changed = true;
      }
    }
    // After the answers, so a call that starts now takes the newest speed.
    for (const cell of started) {
      if (this.inFlight.has(cell.id)) continue;
      this.inFlight.set(cell.id, this.begin(cell, now));
      changed = true;
    }
    if (!changed) return;
    this.version += 1;
    this.listeners.forEach((listener) => listener());
  }

  /** The call on its way for a leased cell. */
  working(cell: CellView): Working {
    let held = this.inFlight.get(cell.id);
    if (!held) {
      // Leased by the answer to an action, which is not noted here.
      held = this.begin(cell, performance.now());
      this.inFlight.set(cell.id, held);
    }
    return held;
  }

  /** The answer this cell was just given, if it was just given one. */
  answered(cellId: number, now = performance.now()): Answered | undefined {
    const answer = this.fresh.get(cellId);
    return answer && now - answer.at <= FRESH_MS ? answer : undefined;
  }

  /** The cells the work is at: those in flight, else the one answered last. */
  frontier(): readonly Spot[] {
    if (this.inFlight.size) return [...this.inFlight.values()];
    return this.latest ? [this.latest] : [];
  }

  /** How long the newest finished call took. */
  lastCallMs(): number | null {
    return this.last?.ms ?? null;
  }

  /**
   * The pace from what is in flight now; 0 when that cannot be told. The
   * summary's rate spans a minute, so it reads low for a while after a pause.
   */
  cellsPerMin(): number {
    return this.meanMs === null ? 0 : (this.inFlight.size * 60_000) / this.meanMs;
  }

  private begin(cell: CellView, now: number): Working {
    // Columns differ a lot (yes/no against a paragraph): the column's own last
    // call is the better guess, any last call the next best.
    const expectedMs = this.columns.get(cell.column_id)?.ms ?? this.last?.ms ?? null;
    return { rowIdx: cell.row_idx, columnId: cell.column_id, since: now, expectedMs };
  }

  private remember(id: number, seq: number): void {
    this.seqs.delete(id);
    this.seqs.set(id, seq);
    if (this.seqs.size > REMEMBERED) this.seqs.delete(this.seqs.keys().next().value!);
  }
}
