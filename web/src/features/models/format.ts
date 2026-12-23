/** Sizes as the people who publish models write them. */

const UNITS = ["B", "KB", "MB", "GB", "TB"];

/** A file or disk size, in thousands, as Ollama counts. A dash when unknown. */
export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes < 0) return "—";
  let value = bytes;
  let unit = 0;
  // 999.96 MB rounds to "1000.0 MB": say GB from there.
  while (unit < UNITS.length - 1 && value >= 999.95) {
    value /= 1000;
    unit += 1;
  }
  return `${unit === 0 ? Math.round(value) : value.toFixed(1)} ${UNITS[unit]}`;
}

/** Memory, which is counted in 1024s: 8192 MB is 8 GB. */
export function formatMemory(megabytes: number | null | undefined): string {
  if (!megabytes) return "—";
  if (megabytes < 1024) return `${megabytes} MB`;
  const gigabytes = megabytes / 1024;
  return `${Number.isInteger(gigabytes) ? gigabytes : gigabytes.toFixed(1)} GB`;
}
