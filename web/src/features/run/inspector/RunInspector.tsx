/** The selected cell, beside the grid (DESIGN §13). */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useRef } from "react";
import { flushSync } from "react-dom";
import { imageUrl, isImageSpec } from "@/features/images/spec";
import { useCommands, type Command } from "@/features/palette/registry";
import { useKeyHints } from "@/components/shell-slots";
import { EmptyState, LoadingState } from "@/components/states";
import { InspectorPanels } from "@/shell/InspectorPanels";
import { useRunView } from "../context";
import { BLOCK_ROWS, blockOf, type CellView } from "../grid/cellStore";
import { isOnControl, isShortcut } from "../grid/keyGuard";
import { runColumnsQuery, runDataQuery, runKey } from "../grid/queries";
import { CellPanel } from "./CellPanel";
import { useCellActions } from "./useCellActions";
import { useCellKeys } from "./useCellKeys";
import { useKeydown } from "./useKeydown";

export function RunInspector() {
  const { runId, selected, live, inspectorOpen, showInspector } = useRunView();
  // Hidden, its controls are not there to be pressed: only Enter, which opens it.
  useKeyHints([
    { keys: "↵", label: "inspect" },
    ...(inspectorOpen
      ? [
          { keys: "A", label: "accept" },
          { keys: "E", label: "edit" },
          { keys: "X", label: "reject" },
          { keys: "R", label: "re-run" },
        ]
      : []),
  ]);
  const { store, summary } = live;
  const queryClient = useQueryClient();
  const cell = selected ? store.cell(selected.rowIdx, selected.columnId) : undefined;

  const columns = useQuery(runColumnsQuery(runId));
  const spec = columns.data?.outputs.find((c) => c.id === selected?.columnId)?.spec;
  const columnName = spec?.name ?? "…";
  const inputs = useQuery({
    ...runDataQuery(runId, blockOf(selected?.rowIdx ?? 0), BLOCK_ROWS),
    enabled: selected !== null,
  });
  const record = inputs.data?.rows.find((row) => row.idx === selected?.rowIdx)?.data;

  const apply = useCallback((changed: CellView) => store.apply([changed]), [store]);
  const image = spec ? isImageSpec(spec) : imageUrl(cell?.value) !== null;
  const actions = useCellActions(
    cell,
    (changed) => {
      store.apply([changed]);
      void queryClient.invalidateQueries({ queryKey: runKey(runId) });
    },
    { image },
  );
  useCellKeys(actions, inspectorOpen);

  const panel = useRef<HTMLDivElement>(null);
  useKeydown((event) => {
    const inside = panel.current?.contains(event.target as Node) ?? false;
    if (event.key === "Escape" && inside && isShortcut(event)) {
      document.querySelector<HTMLElement>("[role='grid']")?.focus();
      event.preventDefault();
    } else if (event.key === "Enter" && selected && isShortcut(event) && !isOnControl(event)) {
      // It cannot take the focus before it is shown.
      flushSync(() => showInspector(true));
      panel.current?.focus();
      event.preventDefault();
    }
  });

  const commands: Command[] = summary
    ? [
        {
          id: "inspector",
          group: `Run ${summary.number}`,
          label: inspectorOpen ? "Hide inspector" : "Show inspector",
          run: () => showInspector(!inspectorOpen),
        },
      ]
    : [];
  if (cell && inspectorOpen) {
    const group = `Row ${cell.row_idx + 1} · ${columnName}`;
    if (actions.can.accept)
      commands.push({ id: "accept", group, label: "Accept answer", keys: "A", run: actions.accept });
    if (actions.can.edit)
      commands.push({ id: "edit", group, label: "Edit answer", keys: "E", run: actions.edit });
    if (actions.can.reject)
      commands.push({ id: "reject", group, label: "Reject answer", keys: "X", run: actions.reject });
    if (actions.can.rerun)
      commands.push({ id: "rerun", group, label: "Re-run cell", keys: "R", run: actions.rerun });
  }
  useCommands(commands);

  return (
    <div
      ref={panel}
      tabIndex={-1}
      role="group"
      aria-label="Selected cell"
      className="h-full p-3 focus-visible:-outline-offset-2"
    >
      {!selected ? (
        <EmptyState title="No cell selected" className="px-2">
          Click an answer, or press J, to see how it was made.
        </EmptyState>
      ) : !cell ? (
        <LoadingState label="Loading cell…" />
      ) : (
        <>
          {record && (
            <p className="mb-2 line-clamp-3 break-words text-muted">
              {Object.values(record).join(" · ")}
            </p>
          )}
          <CellPanel
            key={cell.id}
            cell={cell}
            columnName={columnName}
            spec={spec}
            actions={actions}
            onFresh={apply}
          />
          {summary && (
            <InspectorPanels
              projectId={summary.project_id}
              runId={runId}
              columnName={columnName}
              cell={cell}
            />
          )}
        </>
      )}
    </div>
  );
}
