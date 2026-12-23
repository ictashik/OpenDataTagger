/**
 * Accept, edit, reject and re-run one cell, for the inspector and the review
 * queue alike: their buttons and their keys do the same thing.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, unwrap } from "@/api/client";
import type { CellView } from "../grid/cellStore";

export type CellAction = "accept" | "edit" | "reject" | "rerun";

export const cellKey = (cellId: number) => ["cockpit", "cell", cellId] as const;

/**
 * What the server takes from each state (DESIGN §5, §6).
 *
 * A picture is narrower. An `accept` after an `edit` puts the model's first
 * picture back (§5: the latest review wins), so it is offered only while there
 * is no review; and nobody types a file name: a picture is chosen instead.
 */
export function allowedActions(
  cell: CellView | undefined,
  image = false,
): Record<CellAction, boolean> {
  const answered = cell?.status === "done" || cell?.status === "skipped";
  const settled = answered || cell?.status === "failed";
  return {
    accept: answered && (image ? !cell?.review : cell?.review?.action !== "accept"),
    edit: !image && settled,
    reject: answered && cell?.review?.action !== "reject",
    rerun: settled,
  };
}

interface Request {
  id: number;
  action: CellAction;
  value?: string;
}

function send({ id, action, value }: Request): Promise<CellView> {
  const path = { cell_id: id };
  return action === "rerun"
    ? unwrap(api.POST("/api/cells/{cell_id}/rerun", { params: { path } }))
    : unwrap(
        api.POST("/api/cells/{cell_id}/review", { params: { path }, body: { action, value } }),
      );
}

export function useCellActions(
  cell: CellView | undefined,
  onChanged: (changed: CellView, action: CellAction) => void,
  /** The column makes pictures. */
  { image = false }: { image?: boolean } = {},
) {
  const queryClient = useQueryClient();
  // Each belongs to the cell it was opened on, and is gone when another is shown.
  const [editingId, setEditingId] = useState<number | null>(null);
  const [confirmingId, setConfirmingId] = useState<number | null>(null);
  const mutation = useMutation({
    mutationFn: send,
    onSuccess: (changed, { id, action }) => {
      setEditingId(null);
      onChanged(changed, action);
      void queryClient.invalidateQueries({ queryKey: cellKey(id) });
    },
  });
  const can = allowedActions(cell, image);
  const run = (action: CellAction, value?: string) => {
    if (!cell || !can[action] || mutation.isPending) return;
    mutation.mutate({ id: cell.id, action, value });
  };
  const own = mutation.variables?.id === cell?.id;
  return {
    can,
    pending: mutation.isPending,
    error: own ? mutation.error : null,
    editing: cell !== undefined && editingId === cell.id && can.edit,
    confirmingRerun: cell !== undefined && confirmingId === cell.id,
    accept: () => run("accept"),
    reject: () => run("reject"),
    edit: () => {
      if (cell && can.edit) setEditingId(cell.id);
    },
    cancelEdit: () => setEditingId(null),
    save: (value: string) => run("edit", value),
    /** Takes another of the cell's pictures: an edit holding its file. */
    choose: (file: string) => {
      const settled = ["done", "skipped", "failed"].includes(cell?.status ?? "");
      if (cell && settled && !mutation.isPending)
        mutation.mutate({ id: cell.id, action: "edit", value: file });
    },
    /** A re-run removes a person's review, so that is asked first. */
    rerun: () => {
      if (cell?.review && can.rerun) setConfirmingId(cell.id);
      else run("rerun");
    },
    confirmRerun: () => {
      setConfirmingId(null);
      run("rerun");
    },
    cancelRerun: () => setConfirmingId(null),
  };
}

export type CellController = ReturnType<typeof useCellActions>;
