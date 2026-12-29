import { isShortcut } from "../grid/keyGuard";
import type { CellController } from "./useCellActions";
import { useKeydown } from "./useKeydown";

/** A accept, E edit, X reject, R re-run (DESIGN §13). */
export function useCellKeys(cell: CellController, enabled = true): void {
  useKeydown((event) => {
    if (!enabled || event.repeat || !isShortcut(event)) return;
    const key = event.key.toLowerCase();
    if (key === "a" && cell.can.accept) cell.accept();
    else if (key === "e" && cell.can.edit) cell.edit();
    else if (key === "x" && cell.can.reject) cell.reject();
    else if (key === "r" && cell.can.rerun) cell.rerun();
    else return;
    event.preventDefault();
  });
}
