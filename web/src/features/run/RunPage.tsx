/**
 * The cockpit's layout. Each part lives in its own folder and takes no props:
 * it reads the run id and the selection from useRunView().
 */
import { useId } from "react";
import { useParams } from "react-router";
import { CountsPanel } from "@/features/analytics/CountsPanel";
import { cn } from "@/lib/cn";
import { ResizeSeparator, usePanelHeight, usePanelWidth } from "@/shell/ResizeSeparator";
import { RunViewProvider, useRunView } from "./context";
import { RunGrid } from "./grid/RunGrid";
import { RunHeader } from "./grid/RunHeader";
import { RunInspector } from "./inspector/RunInspector";
import { RunLanes } from "./lanes/RunLanes";

/** The grid with the inspector beside it, and the machines and counts below. */
function Cockpit() {
  const inspector = usePanelWidth("run-inspector", { min: 200, max: 560, initial: 272 });
  const machines = usePanelHeight("run-machines", { min: 36, max: 480, initial: 88 });
  const { inspectorOpen: open, showInspector } = useRunView();
  const id = useId();
  return (
    <div
      className={cn(
        "relative grid h-full grid-rows-[minmax(0,1fr)_auto_auto]",
        open
          ? "grid-cols-[minmax(0,1fr)_var(--odt-panel-run-inspector)]"
          : "grid-cols-[minmax(0,1fr)_1.75rem]",
      )}
      style={{ ...inspector.style, ...machines.style }}
    >
      <section aria-label="Grid" className="min-h-0 overflow-auto">
        <RunGrid />
      </section>
      {/* Along the grid and inspector only, not the lanes and counts below. */}
      {open && (
        <ResizeSeparator
          label="Run inspector"
          panel={inspector}
          side="right"
          className="col-start-1 col-end-3 row-start-1 row-end-2"
        />
      )}
      <aside aria-label="Inspector" className="flex min-h-0 flex-col border-l border-line bg-panel">
        <button
          type="button"
          aria-label={open ? "Hide inspector" : "Show inspector"}
          title={open ? "Hide inspector" : "Show inspector"}
          aria-expanded={open}
          aria-controls={id}
          onClick={() => showInspector(!open)}
          className="shrink-0 self-end px-2 py-1 text-muted hover:text-ink"
        >
          <span aria-hidden>{open ? "»" : "«"}</span>
        </button>
        {/* Hidden, not removed: it still answers Enter. */}
        <div id={id} hidden={!open} className="min-h-0 flex-1 overflow-auto">
          <RunInspector />
        </div>
      </aside>
      <section
        aria-label="Machines"
        className="relative col-span-2 h-[var(--odt-panel-run-machines)] border-t border-line"
      >
        <ResizeSeparator label="Machines" panel={machines} side="bottom" />
        <RunLanes />
      </section>
      <CountsPanel />
    </div>
  );
}

export default function RunPage() {
  const { runId = "" } = useParams();
  return (
    <RunViewProvider key={runId} runId={runId}>
      <h1 className="sr-only">Run</h1>
      <RunHeader />
      <Cockpit />
    </RunViewProvider>
  );
}
