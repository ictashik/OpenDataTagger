/** `extra.retrieval` of a column (§23) as the panel's fields, and back. */

export interface LookupDraft {
  on: boolean;
  topK: string;
}

function object(value: unknown): Record<string, unknown> | undefined {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

/** What v1 wrote: `RetrievalConfig`, a JSON string. */
function fromV1(value: unknown): Record<string, unknown> | undefined {
  if (typeof value !== "string") return object(value);
  try {
    return object(JSON.parse(value));
  } catch {
    return undefined;
  }
}

export function draftOf(extra: Record<string, unknown>): LookupDraft {
  const saved = object(extra["retrieval"]);
  if (saved) return { on: true, topK: String(saved["top_k"] ?? 3) };
  const old = fromV1(extra["RetrievalConfig"]);
  if (old?.["enabled"]) return { on: true, topK: String(old["top_k"] || 3) };
  return { on: false, topK: "3" };
}

/** What to save under `retrieval`, or why it cannot be. Other keys of it stay. */
export function lookupOf(
  draft: LookupDraft,
  extra: Record<string, unknown>,
): { retrieval?: Record<string, unknown>; error?: string } {
  if (!draft.on) return {};
  const topK = Number(draft.topK);
  if (!Number.isInteger(topK) || topK < 1 || topK > 100) {
    return { error: "A whole number from 1 to 100." };
  }
  return { retrieval: { ...object(extra["retrieval"]), top_k: topK } };
}
