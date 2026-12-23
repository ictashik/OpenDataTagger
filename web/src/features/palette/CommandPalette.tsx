/** Mounted once by the app shell, on every screen of the computer layout. */
import { lazy, Suspense, useState } from "react";
import { useKeyHints } from "@/components/shell-slots";
import { isShortcut } from "@/features/run/grid/keyGuard";
import { useKeydown } from "@/features/run/inspector/useKeydown";
import { modKey } from "@/lib/keys";
import { HelpDialog } from "./HelpDialog";

// Downloaded the first time it is opened.
const PaletteDialog = lazy(() =>
  import("./PaletteDialog").then((module) => ({ default: module.PaletteDialog })),
);

export default function CommandPalette() {
  useKeyHints([
    { keys: modKey("K"), label: "commands" },
    { keys: "?", label: "help" },
  ]);
  const [open, setOpen] = useState<"palette" | "help" | null>(null);

  useKeydown((event) => {
    const mod = (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey;
    if (mod && event.key.toLowerCase() === "k") {
      // Works from a text field too, but does not stack on another dialog.
      if (!open && document.querySelector("[role='dialog'], [role='alertdialog']")) return;
      setOpen((current) => (current === "palette" ? null : "palette"));
    } else if (event.key === "?" && isShortcut(event)) {
      setOpen("help");
    } else return;
    event.preventDefault();
  });

  return (
    <>
      {open === "palette" && (
        <Suspense>
          <PaletteDialog onClose={() => setOpen(null)} onHelp={() => setOpen("help")} />
        </Suspense>
      )}
      <HelpDialog open={open === "help"} onOpenChange={(next) => setOpen(next ? "help" : null)} />
    </>
  );
}
