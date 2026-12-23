/**
 * The cockpit's layout. Each part lives in its own folder and takes no props:
 * it reads the run id and the selection from useRunView().
 */
import { useParams } from "react-router";
import { CountsPanel } from "@/features/analytics/CountsPanel";
import { RunViewProvider } from "./context";
import { RunGrid } from "./grid/RunGrid";
import { RunHeader } from "./grid/RunHeader";
import { RunInspector } from "./inspector/RunInspector";
import { RunLanes } from "./lanes/RunLanes";

export default function RunPage() {
  const { runId = "" } = useParams();
  return (
    <RunViewProvider key={runId} runId={runId}>
      <h1 className="sr-only">Run</h1>
      <RunHeader />
      <div className="grid h-full grid-cols-[minmax(0,1fr)_272px] grid-rows-[minmax(0,1fr)_auto_auto]">
        <section aria-label="Grid" className="min-h-0 overflow-auto">
          <RunGrid />
        </section>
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
