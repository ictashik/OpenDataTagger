import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";
import { useKeyHints } from "@/components/shell-slots";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { imageUrl, isImageSpec } from "@/features/images/spec";
import { useCommands } from "@/features/palette/registry";
import { describeCell } from "@/features/run/grid/cellDisplay";
import { BLOCK_ROWS, blockOf, type CellView } from "@/features/run/grid/cellStore";
import { isShortcut } from "@/features/run/grid/keyGuard";
import { runColumnsQuery, runDataQuery, runKey, type RunSummary } from "@/features/run/grid/queries";
import { CellPanel } from "@/features/run/inspector/CellPanel";
import { useCellActions } from "@/features/run/inspector/useCellActions";
import { useCellKeys } from "@/features/run/inspector/useCellKeys";
import { useKeydown } from "@/features/run/inspector/useKeydown";
import { cn } from "@/lib/cn";
import { formatCount } from "@/lib/format";
import { ResizeSeparator, usePanelWidth } from "@/shell/ResizeSeparator";
import type { ReviewMode } from "./queue";
import { useQueue } from "./useQueue";

/** Items of the list drawn around the current one. */
const BEFORE = 20;
const AFTER = 60;

export function ReviewQueue({
  run,
  mode,
  onCheckAll,
}: {
  run: RunSummary;
  mode: ReviewMode;
  /** Switches to the unreviewed answers. */
  onCheckAll: () => void;
}) {
  useKeyHints([
    { keys: "J K", label: "next, previous" },
    { keys: "A", label: "accept" },
    { keys: "E", label: "edit" },
    { keys: "X", label: "reject" },
    { keys: "R", label: "re-run" },
  ]);
  const queueWidth = usePanelWidth("review-queue", { min: 180, max: 480, initial: 260 });
  const [position, setPosition] = useState(0);
  const [reviewed, setReviewed] = useState(0);
  const queue = useQueue(run.id, mode, position);
  const { store, items } = queue;
  const queryClient = useQueryClient();

  const item = items[position];
  const cell = item && store.cell(item.rowIdx, item.columnId);
  const columns = useQuery(runColumnsQuery(run.id));
  const specOf = (id: string) => columns.data?.outputs.find((c) => c.id === id)?.spec;
  const nameOf = (id: string) => specOf(id)?.name ?? "…";
  const inputs = useQuery({
    ...runDataQuery(run.id, blockOf(item?.rowIdx ?? 0), BLOCK_ROWS),
    enabled: item !== undefined,
  });
  const record = inputs.data?.rows.find((row) => row.idx === item?.rowIdx)?.data;

  const apply = useCallback((changed: CellView) => store.apply([changed]), [store]);
  const spec = item && specOf(item.columnId);
  const image = spec ? isImageSpec(spec) : imageUrl(cell?.value) !== null;
  const actions = useCellActions(
    cell,
    (changed, action) => {
      store.apply([changed]);
      void queryClient.invalidateQueries({ queryKey: runKey(run.id) });
      // A re-run is watched; a decision moves on.
      if (action !== "rerun") {
        setReviewed((count) => count + 1);
        setPosition((at) => at + 1);
      }
    },
    { image },
  );
  useCellKeys(actions);

  const step = (by: number) =>
    setPosition((at) => Math.min(Math.max(0, at + by), Math.max(0, items.length - 1)));
  useKeydown((event) => {
    if (!isShortcut(event)) return;
    const key = event.key.toLowerCase();
    if (key === "j") step(1);
    else if (key === "k") step(-1);
    else return;
    event.preventDefault();
  });

  useCommands(
    cell
      ? [
          ...(actions.can.accept
            ? [{ id: "accept", group: "This answer", label: "Accept answer", keys: "A", run: actions.accept }]
            : []),
          ...(actions.can.edit
            ? [{ id: "edit", group: "This answer", label: "Edit answer", keys: "E", run: actions.edit }]
            : []),
          ...(actions.can.reject
            ? [{ id: "reject", group: "This answer", label: "Reject answer", keys: "X", run: actions.reject }]
            : []),
          ...(actions.can.rerun
            ? [{ id: "rerun", group: "This answer", label: "Re-run cell", keys: "R", run: actions.rerun }]
            : []),
        ]
      : [],
  );

  if (queue.error)
    return (
      <ErrorState title="The queue could not be loaded" error={queue.error} onRetry={queue.retry} />
    );

  if (!item) {
    if (queue.searching) return <LoadingState label="Looking for answers…" />;
    const further = queue.more ? (
      <Button onClick={queue.lookFurther}>Look further</Button>
    ) : position > 0 ? (
      <Button onClick={() => step(-1)}>Back to the last one</Button>
    ) : mode !== "all" ? (
      <Button onClick={onCheckAll}>Check unreviewed answers</Button>
    ) : undefined;
    return (
      <EmptyState
        title={reviewed > 0 ? "All done for now" : "Nothing to review"}
        action={further}
      >
        {reviewed > 0
          ? `You reviewed ${formatCount(reviewed)} ${reviewed === 1 ? "answer" : "answers"}.`
          : mode === "flagged"
            ? "No answer of this run is flagged."
            : mode === "failed"
              ? "No failed cell of this run is waiting for a person."
              : "No answer of this run is waiting for a review."}
      </EmptyState>
    );
  }

  const first = Math.max(0, position - BEFORE);
  return (
    <div
      className="relative grid min-h-0 flex-1 grid-cols-[var(--odt-panel-review-queue)_minmax(0,1fr)] border-t border-line"
      style={queueWidth.style}
    >
      <ol aria-label="Queue" className="min-h-0 overflow-auto border-r border-line">
        {items.slice(first, position + AFTER).map((entry, offset) => {
          const index = first + offset;
          const held = store.cell(entry.rowIdx, entry.columnId);
          const shown = held && describeCell(held, isImageSpec(specOf(entry.columnId)));
          return (
            <li key={`${entry.rowIdx}-${entry.columnId}`}>
              <button
                type="button"
                aria-current={index === position ? "true" : undefined}
                ref={(element) => {
                  if (index === position) element?.scrollIntoView?.({ block: "nearest" });
                }}
                onClick={() => setPosition(index)}
                className={cn(
                  "flex w-full items-center gap-2 border-b border-line px-3 py-1 text-left",
                  // The same full border as the rail's selected item (#86).
                  index === position && "bg-panel shadow-[inset_0_0_0_1px_var(--accent)]",
                )}
              >
                <span className="w-12 shrink-0 text-right text-muted">{entry.rowIdx + 1}</span>
                <span className="min-w-0 flex-1 truncate">{nameOf(entry.columnId)}</span>
                <span className="max-w-[40%] truncate text-muted">
                  {held?.review ? "✓ " : ""}
                  {shown?.text}
                </span>
              </button>
            </li>
          );
        })}
        {queue.more && !queue.searching && items.length < position + 6 && (
          <li className="p-2">
            <Button size="sm" onClick={queue.lookFurther}>
              Look further
            </Button>
          </li>
        )}
      </ol>
      <ResizeSeparator label="Queue list" panel={queueWidth} side="left" />
      <section aria-label="Current answer" className="min-h-0 overflow-auto p-4">
        <div className="grid max-w-[70ch] content-start gap-3">
          <p className="text-muted">
            {formatCount(position + 1)} of {formatCount(items.length)}
            {queue.more ? "+" : ""}
            {reviewed > 0 && ` · ${formatCount(reviewed)} reviewed`}
          </p>
          <h2 className="font-semibold">
            Row {item.rowIdx + 1} · {nameOf(item.columnId)}
          </h2>
          {record && (
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5 rounded-md border border-line p-2">
              {Object.entries(record).map(([name, value]) => (
                <div key={name} className="contents">
                  <dt className="text-muted">{name}</dt>
                  <dd className="break-words">{value}</dd>
                </div>
              ))}
            </dl>
          )}
          {cell ? (
            <CellPanel
              key={cell.id}
              cell={cell}
              columnName={nameOf(item.columnId)}
              spec={specOf(item.columnId)}
              actions={actions}
              onFresh={apply}
              heading={false}
            />
          ) : (
            <LoadingState />
          )}
          <div className="flex gap-2 border-t border-line pt-3">
            <Button size="sm" kbd="K" disabled={position === 0} onClick={() => step(-1)}>
              Previous
            </Button>
            <Button size="sm" kbd="J" disabled={position >= items.length - 1} onClick={() => step(1)}>
              Next
            </Button>
          </div>
        </div>
      </section>
    </div>
  );
}
