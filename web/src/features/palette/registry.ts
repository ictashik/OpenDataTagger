/**
 * What the screen in front offers the command palette. A screen registers its
 * commands while it is shown; the palette reads them when it opens.
 */
import { useEffect, useId, useRef } from "react";

export interface Command {
  id: string;
  group: string;
  label: string;
  /** The key that does the same without the palette. */
  keys?: string;
  run: () => void;
}

const sources = new Map<string, () => Command[]>();

export function useCommands(commands: Command[]): void {
  const latest = useRef(commands);
  useEffect(() => {
    latest.current = commands;
  });
  const id = useId();
  useEffect(() => {
    sources.set(id, () => latest.current);
    return () => {
      sources.delete(id);
    };
  }, [id]);
}

export function registeredCommands(): Command[] {
  return [...sources.values()].flatMap((commands) => commands());
}
