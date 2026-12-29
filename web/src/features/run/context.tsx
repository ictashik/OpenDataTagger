/**
 * What the parts of the run screen share. The grid (T23) selects a cell, the
 * inspector (T24) shows it, and both read the same live data.
 */
import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from "react";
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
  /** Whether the inspector is shown; the browser remembers it. */
  inspectorOpen: boolean;
  showInspector: (open: boolean) => void;
}

const RunViewContext = createContext<RunView | null>(null);

const INSPECTOR_KEY = "odt.inspector-open";

function storedOpen(): boolean {
  try {
    return window.localStorage.getItem(INSPECTOR_KEY) !== "0";
  } catch {
    return true;
  }
}

export function RunViewProvider({ runId, children }: { runId: string; children: ReactNode }) {
  const [selected, select] = useState<CellSelection | null>(null);
  const live = useRunLive(runId);
  const [inspectorOpen, setInspectorOpen] = useState(storedOpen);
  const showInspector = useCallback((open: boolean) => {
    setInspectorOpen(open);
    try {
      window.localStorage.setItem(INSPECTOR_KEY, open ? "1" : "0");
    } catch {
      // A browser that keeps nothing still hides and shows it.
    }
  }, []);
  const value = useMemo(
    () => ({ runId, selected, select, live, inspectorOpen, showInspector }),
    [runId, selected, live, inspectorOpen, showInspector],
  );
  return <RunViewContext.Provider value={value}>{children}</RunViewContext.Provider>;
}

export function useRunView(): RunView {
  const view = useContext(RunViewContext);
  if (!view) throw new Error("useRunView is only for the run screen");
  return view;
}
