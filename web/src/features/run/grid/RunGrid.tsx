/**
 * One row per record, one column per input and output (DESIGN §13). Only the
 * rows and columns on screen are drawn, and only their blocks of rows are
 * fetched, so a run of 100,000 rows costs the same as a run of 100.
 */
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { useKeyHints } from "@/components/shell-slots";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { useRunView } from "../context";
import { BLOCK_ROWS, blockOf } from "./cellStore";
import { gridColumns } from "./columns";
import { GridRow, type PlacedColumn } from "./GridRow";
import { FILTERS, GridToolbar } from "./GridToolbar";
import { isOnControl, isShortcut } from "./keyGuard";
import {
  cellDomId,
  HEADER_HEIGHT,
  INPUT_WIDTH,
  lowerBound,
  OUTPUT_WIDTH,
  ROW_HEIGHT,
  ROWNUM_WIDTH,
} from "./layout";
import { useRowIndex } from "./live";
import { columnsQuery, inputRowsQuery, projectQuery, rowsKey, type RowFilter } from "./queries";
import { RunNotices } from "./RunNotices";
import { useThrottled } from "./useThrottled";

const NO_ROWS: readonly number[] = [];
/** Dragging the scroll bar passes many blocks; only those rested on are fetched. */
const SETTLE_MS = 60;

const EMPTY_TEXT: Record<RowFilter, string> = {
  all: "This run has no rows yet.",
  failed: "No failed rows.",
  blocked: "No blocked rows.",
  flagged: "No flagged rows.",
};

function parseFilter(value: string | null): RowFilter {
  return FILTERS.find((filter) => filter.id === value)?.id ?? "all";
}

export function RunGrid() {
  useKeyHints([
    { keys: "J K", label: "rows" },
    { keys: "H L", label: "columns" },
    { keys: "/", label: "filter" },
    { keys: "Space", label: "pause" },
  ]);

  const { runId, selected, select, live } = useRunView();
  const { store, summary, ready, act } = live;
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const filter = parseFilter(params.get("filter"));
  const index = useRowIndex(runId, filter);
  const rows = index.data ?? NO_ROWS;

  // --- what the columns are ----------------------------------------------------
  const project = useQuery(projectQuery(summary?.project_id));
  const outputs = useQuery(columnsQuery(summary?.project_id));
  const inputNames = project.data?.dataset?.columns;
  const outputIds = store.columnIds();
  const columns = useMemo(
    () => gridColumns(inputNames ?? [], outputIds, outputs.data ?? []),
    [inputNames, outputIds, outputs.data],
  );
  const outputColumns = useMemo(() => columns.filter((c) => c.kind === "output"), [columns]);

  // --- virtualisation ------------------------------------------------------------
  const scroller = useRef<HTMLDivElement>(null);
  const getScrollElement = useCallback(() => scroller.current, []);
  // eslint-disable-next-line react-hooks/incompatible-library -- nothing here is compiled
  const rowVirtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement,
    estimateSize: () => ROW_HEIGHT,
    overscan: 12,
  });
  const viewportWidth = rowVirtualizer.scrollRect?.width ?? 0;
  const widths = useMemo(() => {
    const base = columns.map((c) => (c.kind === "input" ? INPUT_WIDTH : OUTPUT_WIDTH));
    const spare = viewportWidth - ROWNUM_WIDTH - base.reduce((sum, width) => sum + width, 0);
    const extra = columns.length ? Math.max(0, Math.floor(spare / columns.length)) : 0;
    return base.map((width) => width + extra);
  }, [columns, viewportWidth]);
  const columnVirtualizer = useVirtualizer({
    horizontal: true,
    count: columns.length,
    getScrollElement,
    estimateSize: (i) => widths[i] ?? OUTPUT_WIDTH,
    overscan: 2,
    scrollMargin: ROWNUM_WIDTH,
  });
  useLayoutEffect(() => columnVirtualizer.measure(), [columnVirtualizer, widths]);

  const drawnColumns = columnVirtualizer.getVirtualItems();
  const totalWidth = columnVirtualizer.getTotalSize();
  const before = drawnColumns.length ? drawnColumns[0].start - ROWNUM_WIDTH : 0;
  const after = drawnColumns.length
    ? totalWidth - (drawnColumns[drawnColumns.length - 1].end - ROWNUM_WIDTH)
    : 0;
  const placed: PlacedColumn[] = drawnColumns.map((item) => ({
    ...columns[item.index],
    index: item.index,
    width: item.size,
  }));
  const placedKey = placed.map((c) => `${c.id}:${c.width}:${c.name}`).join("|");
  // eslint-disable-next-line react-hooks/exhaustive-deps -- the key holds what rows draw
  const shownColumns = useMemo(() => placed, [placedKey]);
  const drawnRows = rowVirtualizer.getVirtualItems();

  // --- loading the blocks in view ------------------------------------------------
  const wantedKey = [...new Set(drawnRows.map((item) => blockOf(rows[item.index])))].join(",");
  const [blocks, setBlocks] = useState<number[]>([]);
  useEffect(() => {
    const next = wantedKey ? wantedKey.split(",").map(Number) : [];
    const timer = setTimeout(() => setBlocks(next), SETTLE_MS);
    return () => clearTimeout(timer);
  }, [wantedKey]);
  useEffect(() => {
    if (ready) for (const block of blocks) void store.load(block);
  }, [ready, blocks, store]);
  const inputData = useQueries({
    queries: blocks.map((block) => inputRowsQuery(summary?.project_id, block, BLOCK_ROWS)),
    combine: useCallback(
      (results: { data?: { rows: { idx: number; data: Record<string, string> }[] } }[]) =>
        new Map(results.flatMap((r) => r.data?.rows.map((row) => [row.idx, row.data]) ?? [])),
      [],
    ),
  });
  useEffect(() => store.pin(selected?.rowIdx ?? null), [store, selected]);

  // --- following changes without moving the reader ------------------------------
  const counts = summary?.counts;
  const filterCount =
    filter === "failed"
      ? counts?.failed
      : filter === "blocked"
        ? counts?.blocked
        : filter === "flagged"
          ? summary?.needs_review
          : undefined;
  const settledCount = useThrottled(filterCount, 2_000);
  useEffect(() => {
    if (filter !== "all")
      void queryClient.invalidateQueries({ queryKey: rowsKey(runId, filter) });
  }, [settledCount, filter, runId, queryClient]);

  // `blocked` is worked out when read, so a change in it needs a fresh read.
  const blocked = useThrottled(counts?.blocked, 3_000);
  const inView = useRef(blocks);
  useEffect(() => {
    inView.current = blocks;
  });
  const lastBlocked = useRef(blocked);
  useEffect(() => {
    if (lastBlocked.current !== undefined && lastBlocked.current !== blocked)
      store.reload(inView.current);
    lastBlocked.current = blocked;
  }, [blocked, store]);

  const anchor = useRef<{ rowIdx: number; offset: number } | null>(null);
  useLayoutEffect(() => {
    anchor.current = null;
    if (scroller.current) scroller.current.scrollTop = 0;
  }, [filter]);
  useLayoutEffect(() => {
    const held = anchor.current;
    if (held && scroller.current)
      scroller.current.scrollTop = lowerBound(rows, held.rowIdx) * ROW_HEIGHT + held.offset;
  }, [rows]);
  const rememberTop = () => {
    const top = scroller.current?.scrollTop ?? 0;
    const first = Math.floor(top / ROW_HEIGHT);
    anchor.current =
      top > 0 && rows[first] !== undefined
        ? { rowIdx: rows[first], offset: top - first * ROW_HEIGHT }
        : null;
  };

  // --- selection and keys ----------------------------------------------------------
  const scrollTo = useCallback(
    (row: number, column?: number) => {
      const element = scroller.current;
      if (!element) return;
      const top = row * ROW_HEIGHT;
      const visible = element.clientHeight - HEADER_HEIGHT;
      if (top < element.scrollTop) element.scrollTop = top;
      else if (top + ROW_HEIGHT > element.scrollTop + visible)
        element.scrollTop = top + ROW_HEIGHT - visible;
      if (column === undefined) return;
      const left = widths.slice(0, column).reduce((sum, width) => sum + width, 0);
      const right = left + widths[column] + ROWNUM_WIDTH;
      if (left < element.scrollLeft) element.scrollLeft = left;
      else if (right > element.scrollLeft + element.clientWidth)
        element.scrollLeft = right - element.clientWidth;
    },
    [widths],
  );

  const selectAt = (row: number, output: number) => {
    const column = outputColumns[output];
    if (rows[row] === undefined || !column) return;
    select({ rowIdx: rows[row], columnId: column.id });
    scrollTo(row, columns.indexOf(column));
  };

  const move = (down: number, right: number) => {
    const clamp = (value: number, length: number) => Math.min(length - 1, Math.max(0, value));
    if (!selected) {
      selectAt(clamp(Math.ceil((scroller.current?.scrollTop ?? 0) / ROW_HEIGHT), rows.length), 0);
      return;
    }
    const row = clamp(lowerBound(rows, selected.rowIdx) + down, rows.length);
    const output = outputColumns.findIndex((c) => c.id === selected.columnId) + right;
    selectAt(row, clamp(output, outputColumns.length));
  };

  const filterButton = useRef<HTMLButtonElement>(null);
  const onKey = (event: KeyboardEvent) => {
    if (!isShortcut(event)) return;
    const focused = scroller.current?.contains(document.activeElement) ?? false;
    const key = event.key.toLowerCase();
    if (key === "j" || (focused && event.key === "ArrowDown")) move(1, 0);
    else if (key === "k" || (focused && event.key === "ArrowUp")) move(-1, 0);
    else if (key === "l" || (focused && event.key === "ArrowRight")) move(0, 1);
    else if (key === "h" || (focused && event.key === "ArrowLeft")) move(0, -1);
    else if (key === "/") filterButton.current?.focus();
    else if (key === " " && focused && !isOnControl(event)) {
      if (summary?.status === "paused") act("resume");
      else if (summary?.status === "running" || summary?.status === "waiting") act("pause");
    } else return;
    event.preventDefault();
  };
  const keyHandler = useRef(onKey);
  useEffect(() => {
    keyHandler.current = onKey;
  });
  useEffect(() => {
    const listen = (event: KeyboardEvent) => keyHandler.current(event);
    window.addEventListener("keydown", listen);
    return () => window.removeEventListener("keydown", listen);
  }, []);

  const onSelect = useCallback(
    (rowIdx: number, columnId: string) => {
      select({ rowIdx, columnId });
      scroller.current?.focus({ preventScroll: true });
    },
    [select],
  );

  const goToRow = (row: number) => {
    const found = Math.min(rows.length - 1, lowerBound(rows, row - 1));
    if (found < 0) return;
    const output = selected ? outputColumns.findIndex((c) => c.id === selected.columnId) : 0;
    selectAt(found, Math.max(0, output));
    if (scroller.current) scroller.current.scrollTop = found * ROW_HEIGHT;
    scroller.current?.focus({ preventScroll: true });
  };

  // --- what is shown ---------------------------------------------------------------
  if (!summary) {
    return live.summaryError ? (
      <ErrorState
        title="This run could not be loaded"
        error={live.summaryError}
        onRetry={() => void live.refetchSummary()}
      />
    ) : (
      <LoadingState label="Loading run…" />
    );
  }

  const replacedAt = project.data?.dataset?.created_at;
  const active =
    selected && document.getElementById(cellDomId(selected.rowIdx, selected.columnId));

  return (
    <div className="flex h-full min-h-0 flex-col">
      <GridToolbar
        run={summary}
        filter={filter}
        onFilter={(next) => setParams(next === "all" ? {} : { filter: next }, { replace: true })}
        onGoToRow={goToRow}
        rows={index.data?.length}
        activeRef={filterButton}
      />
      <RunNotices
        waiting={summary.status === "waiting" ? (summary.wait_reason ?? "no machine is free") : null}
        stream={ready ? live.stream : null}
        actionError={live.actionError}
        loadError={store.error() ?? index.error ?? outputs.error ?? project.error}
        onRetry={() => {
          store.retryFailed();
          void queryClient.invalidateQueries({ queryKey: ["cockpit"] });
        }}
        dataReplaced={Boolean(
          replacedAt && summary.started_at && replacedAt > summary.started_at,
        )}
      />
      {index.data === undefined ? (
        !index.isError && <LoadingState label="Loading rows…" />
      ) : rows.length === 0 ? (
        <EmptyState title={EMPTY_TEXT[filter]} />
      ) : (
        // A grid takes the arrow keys and names its selected cell (RunGrid keys).
        <div
          ref={scroller}
          role="grid"
          aria-label="Run rows"
          aria-rowcount={rows.length + 1}
          aria-colcount={columns.length + 1}
          aria-activedescendant={active?.id}
          tabIndex={0}
          onScroll={rememberTop}
          className="relative min-h-0 flex-1 overflow-auto focus-visible:-outline-offset-2"
        >
          <div
            role="row"
            aria-rowindex={1}
            className="sticky top-0 z-20 flex border-b border-line bg-panel text-[11px] text-muted"
            style={{ height: HEADER_HEIGHT, width: totalWidth + ROWNUM_WIDTH }}
          >
            <div
              role="columnheader"
              className="sticky left-0 z-10 shrink-0 border-r border-line bg-panel px-2 text-right leading-[27px]"
              style={{ width: ROWNUM_WIDTH }}
            >
              #
            </div>
            <div aria-hidden style={{ width: before }} />
            {shownColumns.map((column) => (
              <div
                key={column.id}
                role="columnheader"
                aria-colindex={column.index + 2}
                title={column.name}
                className="shrink-0 truncate border-r border-line px-2 leading-[27px]"
                style={{ width: column.width }}
              >
                <span className={column.kind === "output" ? "font-medium text-accent" : undefined}>
                  {column.name}
                </span>
                {column.type && <span> · {column.type}</span>}
              </div>
            ))}
          </div>
          <div
            role="rowgroup"
            className="relative"
            style={{ height: rowVirtualizer.getTotalSize(), width: totalWidth + ROWNUM_WIDTH }}
          >
            {drawnRows.map((item) => {
              const rowIdx = rows[item.index];
              return (
                <GridRow
                  key={rowIdx}
                  position={item.index}
                  rowIdx={rowIdx}
                  top={item.start}
                  columns={shownColumns}
                  before={before}
                  after={after}
                  cells={store.row(rowIdx)}
                  inputs={inputData.get(rowIdx)}
                  selectedColumn={selected?.rowIdx === rowIdx ? selected.columnId : null}
                  onSelect={onSelect}
                />
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
