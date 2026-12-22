import { NotBuilt } from "@/components/not-built";
import { useKeyHints } from "@/components/shell-slots";

export function RunInspector() {
  useKeyHints([
    { keys: "↵", label: "inspect" },
    { keys: "A", label: "accept" },
    { keys: "E", label: "edit" },
    { keys: "X", label: "reject" },
    { keys: "R", label: "re-run" },
  ]);
  return (
    <div className="p-3">
      <NotBuilt task="T24">
        The selected answer: value, explanation, machine, model, tokens, time, attempts and prompt.
      </NotBuilt>
    </div>
  );
}
