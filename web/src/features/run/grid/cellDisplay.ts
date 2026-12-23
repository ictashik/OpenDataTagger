/** One cell in words and a tone. The state is never a colour alone. */
import type { Tone } from "@/components/tone";
import { imageUrl } from "@/features/images/spec";
import type { CellView } from "./cellStore";

export interface CellDisplay {
  text: string;
  /** Beside the text: the machine, or what a person did. */
  note: string | null;
  tone: Tone | null;
  /** The address of the picture to show for the text, in an image column. */
  picture?: string;
}

export function shownValue(value: string | null): string {
  return value === null || value === "" ? "(empty)" : value;
}

/** `image`: the column makes pictures, so a value that names a file is one. */
export function describeCell(cell: CellView, image = false): CellDisplay {
  const picture = image ? imageUrl(cell.effective_value) : null;
  const described = describe(cell, picture ? "picture" : shownValue(cell.effective_value));
  return picture && described.text === "picture" ? { ...described, picture } : described;
}

function describe(cell: CellView, value: string): CellDisplay {
  if (cell.review?.action === "reject") return { text: "rejected", note: null, tone: "muted" };
  if (cell.review?.action === "edit")
    return { text: value, note: value === "picture" ? "✎ chosen" : "✎ edited", tone: null };
  switch (cell.status) {
    case "pending":
      return cell.blocked
        ? { text: "blocked", note: null, tone: "attention" }
        : { text: "queued", note: null, tone: "muted" };
    case "leased":
      return { text: "tagging", note: cell.machine, tone: "working" };
    case "failed":
      // Never a value (I1).
      return { text: "failed", note: `${cell.tries} ${cell.tries === 1 ? "try" : "tries"}`, tone: "failed" };
    case "cancelled":
      return { text: "cancelled", note: null, tone: "muted" };
    case "skipped":
      return { text: value, note: "skipped", tone: "muted" };
    case "done":
      if (cell.review?.action === "accept")
        return { text: value, note: `✓ ${cell.machine ?? "accepted"}`, tone: null };
      if (cell.flag) return { text: value, note: "needs review", tone: "attention" };
      return { text: value, note: cell.machine, tone: null };
    default:
      // A state this app does not know is shown as the server spells it.
      return { text: String(cell.status), note: null, tone: "muted" };
  }
}
