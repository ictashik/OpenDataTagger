/**
 * What a screen can put into the app shell. All of it is removed again when the
 * screen unmounts, and all of it does nothing on the phone layout.
 *
 *   <TopBarContent>…</TopBarContent>   into the top bar (run header)
 *   useKeyHints(HINTS)                 into the key hint bar
 *   useShellProject({ id, name })      the project whose screens the rail lists
 */
/* eslint-disable react-hooks/exhaustive-deps -- effects key on values, not identity */
import {
  createContext,
  useContext,
  useEffect,
  useId,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";

export interface KeyHint {
  keys: string;
  label: string;
}

export interface ShellProject {
  id: string;
  name?: string;
  /** Cells waiting for review; hidden while 0 (DESIGN §11). */
  reviewCount?: number;
}

interface Slots {
  topBarNode: HTMLElement | null;
  setTopBarNode: (node: HTMLElement | null) => void;
  hints: KeyHint[];
  setHints: (id: string, hints: KeyHint[] | null) => void;
  project: ShellProject | null;
  setProject: (project: ShellProject | null) => void;
}

const SlotsContext = createContext<Slots | null>(null);

export function ShellSlotsProvider({ children }: { children: ReactNode }) {
  const [topBarNode, setTopBarNode] = useState<HTMLElement | null>(null);
  const [hintsById, setHintsById] = useState<ReadonlyMap<string, KeyHint[]>>(new Map());
  const [project, setProject] = useState<ShellProject | null>(null);

  const setHints = useState(() => (id: string, hints: KeyHint[] | null) => {
    setHintsById((previous) => {
      const next = new Map(previous);
      if (hints) next.set(id, hints);
      else next.delete(id);
      return next;
    });
  })[0];

  const value = useMemo<Slots>(
    () => ({
      topBarNode,
      setTopBarNode,
      hints: [...hintsById.values()].flat(),
      setHints,
      project,
      setProject,
    }),
    [topBarNode, hintsById, setHints, project],
  );

  return <SlotsContext.Provider value={value}>{children}</SlotsContext.Provider>;
}

/** For the shell itself. */
export function useShellSlots(): Slots | null {
  return useContext(SlotsContext);
}

export function TopBarContent({ children }: { children: ReactNode }) {
  const node = useContext(SlotsContext)?.topBarNode;
  return node ? createPortal(children, node) : null;
}

export function useKeyHints(hints: KeyHint[]): void {
  const setHints = useContext(SlotsContext)?.setHints;
  const id = useId();
  useEffect(() => {
    setHints?.(id, hints);
    return () => setHints?.(id, null);
  }, [setHints, id, JSON.stringify(hints)]);
}

export function useShellProject(project: ShellProject | null): void {
  const setProject = useContext(SlotsContext)?.setProject;
  useEffect(() => {
    if (!project) return;
    setProject?.(project);
    return () => setProject?.(null);
  }, [setProject, project?.id, project?.name, project?.reviewCount]);
}
