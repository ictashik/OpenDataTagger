import { EmptyState } from "./states";

/** Placeholder for a screen a later task builds. */
export function NotBuilt({ task, children }: { task: string; children: string }) {
  return (
    <EmptyState
      title={`Not built yet (${task})`}
      className="rounded-lg border border-dashed border-line"
    >
      {children}
    </EmptyState>
  );
}
