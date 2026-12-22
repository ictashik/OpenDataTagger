import { NotBuilt } from "@/components/not-built";
import { useKeyHints } from "@/components/shell-slots";

export function RunGrid() {
  useKeyHints([
    { keys: "J K", label: "rows" },
    { keys: "H L", label: "columns" },
    { keys: "/", label: "filter" },
    { keys: "Space", label: "pause" },
  ]);
  return (
    <div className="p-4">
      <NotBuilt task="T23">
        One row per record, one column per input and output, updating while the run works.
      </NotBuilt>
    </div>
  );
}
