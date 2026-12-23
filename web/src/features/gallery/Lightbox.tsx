/**
 * One cell large: its candidates, how the picture was made, and the same
 * actions. Arrows look at another candidate, J and K at another cell.
 */
import { useRef, useState, type KeyboardEvent } from "react";
import { Link } from "react-router";
import { InlineError } from "@/components/states";
import { TONE_TEXT } from "@/components/tone";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import type { GalleryCell, GalleryImage } from "@/features/images/data";
import { promptOf, settingsOf } from "@/features/images/params";
import { Picture } from "@/features/images/Picture";
import { formatElapsed } from "@/features/run/inspector/CellPanel";
import { cn } from "@/lib/cn";
import {
  approvalOf,
  canReject,
  canRerun,
  candidatesOf,
  faceOf,
  nameOf,
  stateOf,
  titleOf,
} from "./state";

const OFF = "aria-disabled:opacity-40 aria-disabled:hover:border-line";

export function Lightbox({
  item,
  busy,
  error,
  first,
  last,
  onClose,
  onReturnFocus,
  onStep,
  onApprove,
  onReject,
  onRetry,
}: {
  item: GalleryCell;
  busy: boolean;
  error: unknown;
  /** No cell before or after this one on the page. */
  first: boolean;
  last: boolean;
  onClose: () => void;
  /** Focus goes back to the card last looked at. */
  onReturnFocus: () => void;
  onStep: (by: number) => void;
  onApprove: (image: GalleryImage | undefined) => void;
  onReject: () => void;
  onRetry: (sameSeed: boolean) => void;
}) {
  // null follows the cell: the picture it holds, or the newest.
  const [looking, setLooking] = useState<string | null>(null);
  const content = useRef<HTMLDivElement>(null);
  const candidates = candidatesOf(item);
  // An id of another cell's picture is not found, so moving on starts afresh.
  const viewed = candidates.find((i) => i.id === looking) ?? faceOf(item) ?? candidates[0];
  const at = viewed ? candidates.indexOf(viewed) : 0;
  const approval = approvalOf(item, viewed);
  const state = stateOf(item);
  const held = viewed !== undefined && viewed.id === item.shown;
  const approveLabel =
    approval && !held
      ? "Use this picture"
      : !approval && held && ["accept", "edit"].includes(item.review?.action ?? "")
        ? "Approved ✓"
        : "Approve";

  const look = (by: number) => {
    const next = candidates[Math.min(candidates.length - 1, Math.max(0, at + by))];
    if (next) setLooking(next.id);
  };
  const approve = () => approval && !busy && onApprove(viewed);
  const reject = () => canReject(item) && !busy && onReject();
  const retry = (sameSeed: boolean) => {
    if (!canRerun(item) || busy || (sameSeed && candidates.length === 0)) return;
    setLooking(null);
    onRetry(sameSeed);
  };

  const keys = (event: KeyboardEvent) => {
    if (event.metaKey || event.ctrlKey || event.altKey || event.repeat) return;
    const key = event.key.toLowerCase();
    if (key === "arrowleft" || key === "h") look(-1);
    else if (key === "arrowright" || key === "l") look(1);
    else if (key === "j") onStep(1);
    else if (key === "k") onStep(-1);
    else if (key === "a") approve();
    else if (key === "x") reject();
    else if (key === "r") retry(false);
    else if (key === "s") retry(true);
    else return;
    event.preventDefault();
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        ref={content}
        title={`${titleOf(item)} · ${item.column}`}
        description={`Row ${item.row_idx + 1}, run ${item.run_number} of ${item.project_name}`}
        className="max-w-5xl"
        onKeyDown={keys}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          content.current?.focus();
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          onReturnFocus();
        }}
      >
        <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_17rem]">
          <div className="grid content-start gap-2">
            <div className="flex min-h-48 items-center justify-center rounded-md bg-bg">
              {viewed ? (
                <Picture
                  src={viewed.url}
                  alt={`Picture ${at + 1} of ${nameOf(item)}`}
                  className="max-h-[60vh] max-w-full object-contain"
                />
              ) : (
                <p className="p-6 text-muted">No picture was made.</p>
              )}
            </div>
            {candidates.length > 1 && (
              <ul aria-label="Candidates" className="flex flex-wrap gap-1.5">
                {candidates.map((image, index) => (
                  <li key={image.id} className="grid justify-items-center">
                    <button
                      type="button"
                      aria-pressed={image.id === viewed?.id}
                      aria-label={
                        `Picture ${index + 1}` +
                        (image.id === item.shown ? ", in use" : "") +
                        (image.current ? "" : ", made before a re-run")
                      }
                      onClick={() => setLooking(image.id)}
                      className={cn(
                        "rounded-md border-2 p-0.5",
                        image.id === viewed?.id ? "border-accent" : "border-line",
                      )}
                    >
                      <Picture src={image.url} alt="" className="size-14 rounded object-contain" />
                    </button>
                    <span className="text-[10px] text-muted">
                      {image.id === item.shown ? "in use" : image.current ? index + 1 : "earlier"}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="grid content-start gap-2">
            <p role="status" className={cn("break-words", TONE_TEXT[state.tone])}>
              {state.word}
            </p>
            {item.status === "failed" && item.error && (
              <p className="break-words text-failed">✕ {item.error}</p>
            )}
            <div role="group" aria-label="Actions" className="flex flex-wrap gap-1.5">
              <Button
                size="sm"
                kbd="A"
                className={cn("border-accent text-accent", OFF)}
                aria-disabled={!approval || busy}
                onClick={approve}
              >
                {approveLabel}
              </Button>
              <Button
                size="sm"
                kbd="X"
                className={OFF}
                aria-disabled={!canReject(item) || busy}
                onClick={reject}
              >
                Reject
              </Button>
              <Button
                size="sm"
                kbd="R"
                className={OFF}
                aria-disabled={!canRerun(item) || busy}
                onClick={() => retry(false)}
              >
                Retry
              </Button>
              <Button
                size="sm"
                kbd="S"
                className={OFF}
                aria-disabled={!canRerun(item) || candidates.length === 0 || busy}
                onClick={() => retry(true)}
              >
                Same seed
              </Button>
            </div>
            <InlineError error={error} />
            {viewed && (
              <>
                <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-[11px]">
                  {(
                    [
                      ["seed", String(viewed.seed)],
                      ["model", viewed.model],
                      ["machine", viewed.machine],
                      ["time", formatElapsed(viewed.elapsed_ms)],
                      ...settingsOf(viewed.params),
                    ] as const
                  ).map(([name, value]) => (
                    <div key={name} className="contents">
                      <dt className="text-muted">{name}</dt>
                      <dd className="break-words">{value}</dd>
                    </div>
                  ))}
                </dl>
                <details>
                  <summary>Prompt sent</summary>
                  <pre className="mt-1 rounded-md border border-line bg-bg p-2 text-[11px] break-words whitespace-pre-wrap">
                    {promptOf(viewed.params)}
                  </pre>
                </details>
              </>
            )}
            <Link to={`/runs/${item.run_id}`} className="underline">
              Open the run
            </Link>
            <div className="flex gap-2 border-t border-line pt-2">
              <Button
                size="sm"
                kbd="K"
                className={OFF}
                aria-disabled={first}
                onClick={() => !first && onStep(-1)}
              >
                Previous
              </Button>
              <Button
                size="sm"
                kbd="J"
                className={OFF}
                aria-disabled={last}
                onClick={() => !last && onStep(1)}
              >
                Next
              </Button>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
