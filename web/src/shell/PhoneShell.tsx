/** The phone layout (< 768 px): status only, so no rail and no key hints. */
import { Suspense } from "react";
import { Link, Outlet } from "react-router";
import { LoadingState } from "@/components/states";
import { ThemeSwitch } from "@/theme/ThemeSwitch";
import { useScreenTitle } from "./useScreenTitle";

export default function PhoneShell() {
  useScreenTitle();
  return (
    <div className="mx-auto flex min-h-dvh max-w-xl flex-col font-sans text-sm">
      <header className="flex items-center justify-between gap-3 border-b border-line px-4 py-2">
        <Link to="/runs" className="rounded font-semibold">
          <span className="text-accent">ODT</span> · Runs
        </Link>
        <ThemeSwitch />
      </header>
      <main id="main" className="flex-1">
        <Suspense fallback={<LoadingState />}>
          <Outlet />
        </Suspense>
      </main>
    </div>
  );
}
