/** Mounted once by the app shell, on every screen of the computer layout. */
import { useKeyHints } from "@/components/shell-slots";
import { modKey } from "@/lib/keys";

export default function CommandPalette() {
  // T24: these keys open the palette and the help.
  useKeyHints([
    { keys: modKey("K"), label: "commands" },
    { keys: "?", label: "help" },
  ]);
  return null;
}
