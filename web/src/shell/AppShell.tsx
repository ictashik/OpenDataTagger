/** The computer layout (≥ 768 px): top bar, left rail, screen, key hints. */
import { Suspense } from "react";
import { Outlet } from "react-router";
import { ShellSlotsProvider } from "@/components/shell-slots";
import { LoadingState } from "@/components/states";
import CommandPalette from "@/features/palette/CommandPalette";
import { KeyHintBar } from "./KeyHintBar";
import { Rail } from "./Rail";
import { TopBar } from "./TopBar";

export default function AppShell() {
  return (
    <ShellSlotsProvider>
      <div className="grid h-dvh grid-cols-[112px_minmax(0,1fr)] grid-rows-[auto_minmax(0,1fr)_auto]">
        <a
          href="#main"
          className="sr-only rounded bg-panel px-2 py-1 focus:not-sr-only focus:absolute focus:top-1 focus:left-1 focus:z-50"
        >
          Skip to content
        </a>
        <TopBar />
        <Rail />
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
