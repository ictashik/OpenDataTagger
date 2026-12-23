/**
 * The cockpit's layout. Each part lives in its own folder and takes no props:
 * it reads the run id and the selection from useRunView().
 */
import { useParams } from "react-router";
import { CountsPanel } from "@/features/analytics/CountsPanel";
import { ResizeSeparator, usePanelWidth } from "@/shell/ResizeSeparator";
import { RunViewProvider } from "./context";
import { RunGrid } from "./grid/RunGrid";
import { RunHeader } from "./grid/RunHeader";
import { RunInspector } from "./inspector/RunInspector";
import { RunLanes } from "./lanes/RunLanes";

export default function RunPage() {
  const { runId = "" } = useParams();
  const inspector = usePanelWidth("run-inspector", { min: 200, max: 560, initial: 272 });
  return (
    <RunViewProvider key={runId} runId={runId}>
      <h1 className="sr-only">Run</h1>
      <RunHeader />
      <div
        className="relative grid h-full grid-cols-[minmax(0,1fr)_var(--odt-panel-run-inspector)] grid-rows-[minmax(0,1fr)_auto_auto]"
        style={inspector.style}
      >
        <section aria-label="Grid" className="min-h-0 overflow-auto">
          <RunGrid />
        </section>
        {/* Along the grid and inspector only, not the lanes and counts below. */}
        <ResizeSeparator
          label="Run inspector"
          panel={inspector}
          side="right"
          className="col-start-1 col-end-3 row-start-1 row-end-2"
        />
        <aside aria-label="Inspector" className="min-h-0 overflow-auto border-l border-line bg-panel">
          <RunInspector />
        </aside>
        <section aria-label="Machines" className="col-span-2 border-t border-line">
          <RunLanes />
        </section>
        <CountsPanel />
      </div>
    </RunViewProvider>
  );
}
