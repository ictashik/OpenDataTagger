/** Shared number formats, so the cockpit and the phone say the same thing. */

export function formatCount(value: number): string {
  return value.toLocaleString("en-US");
}

const COMPACT = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumFractionDigits: 1,
});

/** "950", "48.4K", "178.8M": for counts too long to compare at a glance. */
export function formatCompact(value: number): string {
  return COMPACT.format(value);
}

/** Whole percent, rounded down: 100 only when everything is done. */
export function percent(done: number, total: number): number {
  if (total <= 0) return 0;
  return Math.min(100, Math.max(0, Math.floor((done / total) * 100)));
}

/** "42 s", "38 min", "4 h 42 m", "4.1 days". A dash when unknown. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return "—";
  }
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 48 * 60) return `${Math.floor(minutes / 60)} h ${minutes % 60} m`;
  return `${(minutes / (24 * 60)).toFixed(1)} days`;
}
