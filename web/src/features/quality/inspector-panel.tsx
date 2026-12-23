/**
 * In the run inspector: the votes a cell collected, each with its machine, and
 * the cell's flag in words (§19, §20). A plain column has neither, so it shows
 * nothing. The detail is fetched under the same key as CellPanel's, so the two
 * panels share one request.
 */
import { useQuery } from "@tanstack/react-query";
import { api, unwrap } from "@/api/client";
import { cellKey } from "@/features/run/inspector/useCellActions";
import type { InspectorPanelProps } from "@/shell/features";
import { flagInWords, roleInWords } from "./flag-in-words";

export default function QualityInspectorPanel({ cell }: InspectorPanelProps) {
  const detail = useQuery({
    queryKey: [...cellKey(cell.id), cell.seq],
    queryFn: () =>
      unwrap(api.GET("/api/cells/{cell_id}", { params: { path: { cell_id: cell.id } } })),
  });

  const votes = detail.data?.votes ?? [];
  const flag = cell.flag;
  if (votes.length === 0 && !flag) return null;

  return (
    <section aria-label="Votes" className="mt-3 grid gap-1.5 border-t border-line pt-2">
      {flag && (
        <p className="break-words text-attention">{flagInWords(flag)}</p>
      )}
      {votes.length > 0 && (
        <ol className="grid gap-1">
          {votes.map((vote) => (
            <li key={vote.id} className="text-[11px]">
              <span className="text-accent">{roleInWords(vote.role)}</span>
              <span className="text-muted">
                {" · "}
                {vote.value} · {vote.machine} · {vote.model}
                {vote.sure !== null && (vote.sure ? " · sure" : " · not sure")}
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}