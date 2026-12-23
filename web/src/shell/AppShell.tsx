/** The computer layout (≥ 768 px): top bar, left rail, screen, key hints. */
import { Suspense } from "react";
import { Outlet } from "react-router";
import { ShellSlotsProvider } from "@/components/shell-slots";
import { LoadingState } from "@/components/states";
import CommandPalette from "@/features/palette/CommandPalette";
import { KeyHintBar } from "./KeyHintBar";
import { Rail } from "./Rail";
import { ResizeSeparator, usePanelWidth } from "./ResizeSeparator";
import { TopBar } from "./TopBar";

export default function AppShell() {
  const rail = usePanelWidth("rail", { min: 88, max: 320, initial: 112 });
  return (
    <ShellSlotsProvider>
      <div
        className="relative grid h-dvh grid-cols-[var(--odt-panel-rail)_minmax(0,1fr)] grid-rows-[auto_minmax(0,1fr)_auto]"
        style={rail.style}
      >
        <a
          href="#main"
          className="sr-only rounded bg-panel px-2 py-1 focus:not-sr-only focus:absolute focus:top-1 focus:left-1 focus:z-50"
        >
          Skip to content
        </a>
        <TopBar />
        <Rail />
        {/* The middle row only: the top and hint bars span the whole width. */}
        <ResizeSeparator
          label="Navigation rail"
          panel={rail}
          side="left"
          className="col-start-1 col-end-3 row-start-2 row-end-3"
        />
        <main id="main" tabIndex={-1} className="min-h-0 overflow-auto">
          <Suspense fallback={<LoadingState />}>
            <Outlet />
          </Suspense>
        </main>
        <KeyHintBar />
        <CommandPalette />
      </div>
    </ShellSlotsProvider>
  );
}
