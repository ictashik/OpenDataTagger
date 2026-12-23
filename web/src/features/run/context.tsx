/**
 * What the parts of the run screen share. The grid (T23) selects a cell, the
 * inspector (T24) shows it, and both read the same live data.
 */
import { createContext, useContext, useMemo, useState, type ReactNode } from "react";
import { useRunLive, type RunLive } from "./grid/live";

export interface CellSelection {
  rowIdx: number;
  columnId: string;
}

export interface RunView {
  runId: string;
  selected: CellSelection | null;
  select: (selection: CellSelection | null) => void;
  live: RunLive;
}

const RunViewContext = createContext<RunView | null>(null);

export function RunViewProvider({ runId, children }: { runId: string; children: ReactNode }) {
  const [selected, select] = useState<CellSelection | null>(null);
  const live = useRunLive(runId);
  const value = useMemo(() => ({ runId, selected, select, live }), [runId, selected, live]);
  return <RunViewContext.Provider value={value}>{children}</RunViewContext.Provider>;
}

export function useRunView(): RunView {
  const view = useContext(RunViewContext);
  if (!view) throw new Error("useRunView is only for the run screen");
  return view;
}
