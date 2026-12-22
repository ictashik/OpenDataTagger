/**
 * What the parts of the run screen share. The grid (T23) selects a cell, the
 * inspector (T24) shows it.
 */
import { createContext, useContext, useMemo, useState, type ReactNode } from "react";

export interface CellSelection {
  rowIdx: number;
  columnId: string;
  cellId: number;
}

export interface RunView {
  runId: string;
  selected: CellSelection | null;
  select: (selection: CellSelection | null) => void;
}

const RunViewContext = createContext<RunView | null>(null);

export function RunViewProvider({ runId, children }: { runId: string; children: ReactNode }) {
  const [selected, select] = useState<CellSelection | null>(null);
  const value = useMemo(() => ({ runId, selected, select }), [runId, selected]);
  return <RunViewContext.Provider value={value}>{children}</RunViewContext.Provider>;
}

export function useRunView(): RunView {
  const view = useContext(RunViewContext);
  if (!view) throw new Error("useRunView is only for the run screen");
  return view;
}
