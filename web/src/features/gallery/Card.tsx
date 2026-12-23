/** One image cell in the gallery: its picture, what it is, what can be done. */
import { TONE_TEXT } from "@/components/tone";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/input";
import type { GalleryCell } from "@/features/images/data";
import { Picture } from "@/features/images/Picture";
import { cn } from "@/lib/cn";
import { approvalOf, canReject, canRerun, faceOf, nameOf, stateOf, titleOf } from "./state";

/** `aria-disabled`, not `disabled`: a button that loses its job keeps the focus. */
const OFF = "aria-disabled:opacity-40 aria-disabled:hover:border-line";

export function Card({
  item,
  showProject,
  tabbable,
  current,
  selected,
  busy,
  onFocus,
  onOpen,
  onToggle,
  onApprove,
  onReject,
  onRetry,
}: {
  item: GalleryCell;
  showProject: boolean;
  /** The one card the Tab key stops at (arrows move among the rest). */
  tabbable: boolean;
  /** The one the letter keys act on. */
  current: boolean;
  selected: boolean;
  busy: boolean;
  onFocus: () => void;
  onOpen: () => void;
  onToggle: () => void;
  onApprove: () => void;
  onReject: () => void;
  onRetry: (sameSeed: boolean) => void;
}) {
  const face = faceOf(item);
  const state = stateOf(item);
  const stop = tabbable ? 0 : -1;
  const act = (allowed: boolean, run: () => void) => ({
    size: "sm" as const,
    tabIndex: stop,
    className: OFF,
    "aria-disabled": !allowed || busy,
    onClick: () => allowed && !busy && run(),
  });
  return (
    <li>
      {/* The card takes the keys (GalleryView): it is a stop on the way through the grid. */}
      <div
        data-card={item.cell_id}
        role="group"
        aria-label={`${titleOf(item)}, ${item.column}: ${state.word}`}
        tabIndex={stop}
        onFocus={onFocus}
        className={cn(
          "grid h-full content-start gap-1 rounded-lg border bg-panel p-1.5",
          current ? "border-accent" : "border-line",
        )}
      >
        <div className="relative">
          <button
            type="button"
            tabIndex={-1}
            aria-label={`Open ${nameOf(item)}`}
            onClick={onOpen}
            className="flex aspect-square w-full items-center justify-center overflow-hidden rounded bg-bg"
          >
            {face ? (
              <Picture
                src={face.url}
                alt={`Picture of ${nameOf(item)}`}
                className={cn(
                  "size-full object-contain",
                  (item.review?.action === "reject" || item.status !== "done") && "opacity-40",
                )}
              />
            ) : (
              <span
                className={cn(
                  "line-clamp-6 p-2 text-[11px] break-words",
                  item.status === "failed" ? "text-failed" : "text-muted",
                )}
              >
                {item.status === "failed" ? `✕ ${item.error ?? "failed"}` : "No picture yet"}
              </span>
            )}
          </button>
          <label className="absolute top-1 left-1 flex rounded bg-panel/90 p-1">
            <Checkbox
              tabIndex={stop}
              checked={selected}
              onChange={onToggle}
              aria-label={`Select ${nameOf(item)}`}
            />
          </label>
          {item.images.length > 1 && (
            <span
              className="pointer-events-none absolute top-1 right-1 rounded bg-panel/90 px-1.5 text-[10px]"
              title={`${item.images.length} pictures`}
            >
              ▦ {item.images.length}
            </span>
          )}
        </div>
        <p className="truncate font-semibold" title={titleOf(item)}>
          {titleOf(item)}
        </p>
        <p className="truncate text-[11px] text-muted">
          {item.column} · run {item.run_number}
          {showProject && ` · ${item.project_name}`}
        </p>
        <p className={cn("truncate text-[11px]", TONE_TEXT[state.tone])} title={state.word}>
          {state.word}
        </p>
        <div className="flex flex-wrap gap-1">
          <Button {...act(approvalOf(item, face) !== null, onApprove)}>Approve</Button>
          <Button {...act(canReject(item), onReject)}>Reject</Button>
          <Button {...act(canRerun(item), () => onRetry(false))}>Retry</Button>
          <Button {...act(canRerun(item) && item.images.length > 0, () => onRetry(true))}>
            Same seed
          </Button>
        </div>
      </div>
    </li>
  );
}
