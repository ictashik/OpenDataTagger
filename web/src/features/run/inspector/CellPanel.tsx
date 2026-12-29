/**
 * One cell in full: the answer and its explanation, who made it, every attempt
 * and the exact prompt, with the actions a person can take.
 */
import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { api, unwrap } from "@/api/client";
import { InlineError } from "@/components/states";
import { TONE_TEXT } from "@/components/tone";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { CellCandidates } from "@/features/images/CellCandidates";
import { Picture } from "@/features/images/Picture";
import { imageUrl, isImageSpec } from "@/features/images/spec";
import { cn } from "@/lib/cn";
import { formatCount } from "@/lib/format";
import { describeCell, shownValue } from "../grid/cellDisplay";
import type { CellView } from "../grid/cellStore";
import type { ColumnSpec } from "../grid/queries";
import { editorFor } from "./editor";
import { Thinking } from "./Thinking";
import { cellKey, type CellController } from "./useCellActions";
import { ValueEditor } from "./ValueEditor";

export function formatElapsed(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

function tokens(prompt: number | null, completion: number | null): string {
  if (prompt === null || completion === null) return "—";
  return `${formatCount(prompt)} in · ${formatCount(completion)} out`;
}

/** Why there is no answer to show. */
function waitingText(cell: CellView): string | null {
  if (cell.status === "pending")
    return cell.blocked
      ? "Waiting for a column before it in this row, which failed. Edit that answer or retry it."
      : "Queued. It will be asked when a machine is free.";
  if (cell.status === "leased") return "A machine is answering this now.";
  if (cell.status === "cancelled") return "The run was stopped before this cell was answered.";
  if (cell.status === "failed" && !cell.review)
    return "No answer. The cell stays empty until one arrives.";
  return null;
}

export function CellPanel({
  cell,
  columnName,
  spec,
  actions,
  onFresh,
  heading = true,
}: {
  cell: CellView;
  columnName: string;
  spec: ColumnSpec | undefined;
  actions: CellController;
  /** The detail is newer than what the screen holds. */
  onFresh: (cell: CellView) => void;
  heading?: boolean;
}) {
  const detail = useQuery({
    queryKey: [...cellKey(cell.id), cell.seq],
    queryFn: () =>
      unwrap(api.GET("/api/cells/{cell_id}", { params: { path: { cell_id: cell.id } } })),
    // The same cell, a moment older, stays up while the next answer is fetched.
    placeholderData: (previous) => (previous?.id === cell.id ? previous : undefined),
    // A screen without live updates still sees a re-run finish.
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "pending" || status === "leased" ? 2_000 : false;
    },
  });
  const data = detail.data;
  useEffect(() => {
    if (data && data.seq > cell.seq) onFresh(data);
  }, [data, cell.seq, onFresh]);

  // Until the run's columns are read, a value that names a picture is one.
  const image = spec ? isImageSpec(spec) : imageUrl(cell.value) !== null;
  const shown = describeCell(cell, image);
  const waiting = waitingText(cell);
  const reviewed = cell.review?.action;
  const { can, pending } = actions;

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] content-start gap-3">
      {heading && (
        <h2 className="font-semibold">
          Row {cell.row_idx + 1} · {columnName}
        </h2>
      )}
      <div>
        <p className="font-sans text-xl font-semibold break-words" data-testid="cell-value">
          {shown.picture ? (
            <Picture
              src={shown.picture}
              alt={`Picture of row ${cell.row_idx + 1}, ${columnName}`}
              className="max-h-72 max-w-full rounded-md border border-line"
            />
          ) : (
            <span className={cn(shown.tone && TONE_TEXT[shown.tone])}>{shown.text}</span>
          )}
        </p>
        <p className="text-muted">
          {reviewed === "accept" && "Accepted by a person."}
          {reviewed === "edit" && (image ? "A person chose this picture." : "Edited by a person.")}
          {reviewed === "reject" &&
            (image ? "Rejected: no picture is used." : "Rejected: it is left empty.")}
          {!reviewed && cell.status === "skipped" && "Skipped by the column's condition."}
          {!reviewed && cell.flag && `Needs review: ${cell.flag}.`}
        </p>
        {!image && (reviewed === "edit" || reviewed === "reject") && cell.value !== null && (
          <p className="text-muted">The model answered: {shownValue(cell.value)}</p>
        )}
        {waiting && <p className="font-sans text-muted">{waiting}</p>}
        {/* Once a person has answered, the old error is in the attempts. */}
        {cell.error && !cell.review && (
          <p className="break-words text-failed">✕ {cell.error}</p>
        )}
      </div>
      {cell.explanation && <p className="font-sans break-words">{cell.explanation}</p>}
      {image && (
        <CellCandidates cell={cell} pending={pending} onChoose={actions.choose} />
      )}

      {actions.editing && data ? (
        <ValueEditor
          editor={editorFor(data.prompt?.schema as Record<string, unknown> | undefined, spec)}
          initial={cell.effective_value ?? ""}
          pending={pending}
          error={actions.error}
          onSave={actions.save}
          onCancel={actions.cancelEdit}
        />
      ) : (
        <>
          <div role="group" aria-label="Actions" className="flex flex-wrap gap-1.5">
            {/* Not the filled variant: its key hint would not be readable on it. */}
            {can.accept && (
              <Button
                size="sm"
                className="border-accent text-accent"
                kbd="A"
                disabled={pending}
                onClick={actions.accept}
              >
                Accept
              </Button>
            )}
            {can.edit && (
              <Button size="sm" kbd="E" disabled={pending} onClick={actions.edit}>
                Edit
              </Button>
            )}
            {can.reject && (
              <Button size="sm" kbd="X" disabled={pending} onClick={actions.reject}>
                Reject
              </Button>
            )}
            {can.rerun && (
              <Button size="sm" kbd="R" disabled={pending} onClick={actions.rerun}>
                Re-run
              </Button>
            )}
          </div>
          <InlineError error={actions.error} />
        </>
      )}

      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-[11px]">
        <dt className="text-muted">machine</dt>
        <dd className="break-words">{cell.machine ?? "—"}</dd>
        <dt className="text-muted">model</dt>
        <dd className="break-words">{cell.model ?? "—"}</dd>
        {!image && (
          <>
            <dt className="text-muted">tokens</dt>
            <dd>{tokens(cell.prompt_tokens, cell.completion_tokens)}</dd>
          </>
        )}
        <dt className="text-muted">time</dt>
        <dd>{formatElapsed(cell.elapsed_ms)}</dd>
        <dt className="text-muted">tries</dt>
        <dd>{cell.tries}</dd>
      </dl>

      {detail.isError && (
        <div className="grid justify-items-start gap-1">
          <InlineError error={detail.error} />
          <Button size="sm" onClick={() => void detail.refetch()}>
            Try again
          </Button>
        </div>
      )}
      {!data ? (
        !detail.isError && <p className="text-muted">Loading attempts and prompt…</p>
      ) : (
        <>
          <details className="border-t border-line pt-2">
            <summary>Attempts ({data.attempts.length})</summary>
            {data.attempts.length === 0 ? (
              <p className="mt-1 text-muted">No request has been sent for this cell.</p>
            ) : (
              <ol className="mt-1 grid gap-1.5">
                {data.attempts.map((attempt) => (
                  <li key={attempt.id} className="text-[11px]">
                    <p>
                      <span className={attempt.outcome === "ok" ? "text-accent" : "text-failed"}>
                        {attempt.outcome.replaceAll("_", " ")}
                      </span>
                      <span className="text-muted">
                        {" "}
                        · {attempt.served_by ?? "unknown machine"} · {attempt.model} ·{" "}
                        {formatElapsed(attempt.elapsed_ms)}
                      </span>
                    </p>
                    {attempt.error && <p className="break-words text-muted">{attempt.error}</p>}
                    {attempt.thinking && (
                      <Thinking
                        text={attempt.thinking}
                        chars={attempt.thinking_chars}
                        outputTokens={attempt.completion_tokens}
                      />
                    )}
                  </li>
                ))}
              </ol>
            )}
          </details>
          {data.prompt && (
          <details className="border-t border-line pt-2">
            <summary>Exact prompt</summary>
            <p className="mt-1 text-[11px] text-muted">
              As it is built from the run's frozen columns and the row's values now.
            </p>
            {data.prompt.messages.map((message, index) => (
              <div key={index} className="mt-1.5">
                <p className="text-[11px] text-muted">{message.role}</p>
                <pre className="rounded-md border border-line bg-bg p-2 text-[11px] break-words whitespace-pre-wrap">
                  {message.content}
                </pre>
              </div>
            ))}
            {!image && (
              <>
                <p className="mt-1.5 text-[11px] text-muted">answer schema</p>
                <pre className="overflow-auto rounded-md border border-line bg-bg p-2 text-[11px]">
                  {JSON.stringify(data.prompt.schema, null, 2)}
                </pre>
              </>
            )}
          </details>
          )}
        </>
      )}

      <Dialog open={actions.confirmingRerun} onOpenChange={(open) => !open && actions.cancelRerun()}>
        <DialogContent
          title="Run this cell again?"
          description="The review of this answer is removed. The model is asked again."
        >
          <div className="flex justify-end gap-2">
            <Button onClick={actions.cancelRerun}>Keep it</Button>
            <Button variant="danger" onClick={actions.confirmRerun}>
              Re-run
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
