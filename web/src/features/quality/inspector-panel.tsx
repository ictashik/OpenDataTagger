/**
 * In the run inspector: the votes a cell collected, each with its machine, and
 * the cell's flag in words (§19, §20). A plain column has neither, so it shows
 * nothing. The detail is fetched under the same key as CellPanel's, so the two
 * panels share one request. Where a list is verified item by item, each verdict
 * names its item and says why it was rejected.
 */
import { useQuery } from "@tanstack/react-query";
import { api, unwrap, type components } from "@/api/client";
import { runColumnsQuery } from "@/features/run/grid/queries";
import { cellKey } from "@/features/run/inspector/useCellActions";
import type { InspectorPanelProps } from "@/shell/features";
import { flagInWords, roleInWords } from "./flag-in-words";

type Vote = components["schemas"]["Vote"];
type Spec = components["schemas"]["ColumnSpec"];

/**
 * The item each verdict of a list is about, by vote id: the verdicts are cast
 * in the order of the items the answer holds (§20). Empty for every other
 * column.
 */
function itemsByVote(spec: Spec | undefined, votes: Vote[]): Map<number, string> {
  const quality = spec?.extra["quality"] as { verify?: { items?: unknown } } | undefined;
  const answer = votes.find((vote) => vote.role === "answer");
  if (quality?.verify?.items !== true || !answer) return new Map();
  const items = JSON.parse(answer.value) as unknown[];
  return new Map(
    votes
      .filter((vote) => vote.role === "verdict")
      .map((vote, at) => {
        const item = items[at];
        const text = typeof item === "string" ? item : JSON.stringify(item);
        return [vote.id, `item ${at + 1}, ${text}`];
      }),
  );
}

export default function QualityInspectorPanel({ runId, columnName, cell }: InspectorPanelProps) {
  // The settings the run froze, not the column's of today (I2).
  const columns = useQuery(runColumnsQuery(runId));
  const detail = useQuery({
    queryKey: [...cellKey(cell.id), cell.seq],
    queryFn: () =>
      unwrap(api.GET("/api/cells/{cell_id}", { params: { path: { cell_id: cell.id } } })),
  });

  const votes = detail.data?.votes ?? [];
  const flag = cell.flag;
  if (votes.length === 0 && !flag) return null;
  const spec = columns.data?.outputs.find((output) => output.spec.name === columnName)?.spec;
  const items = itemsByVote(spec, votes);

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
              {items.has(vote.id) && (
                <span className="break-words"> on {items.get(vote.id)}</span>
              )}
              <span className="text-muted">
                {" · "}
                {vote.value} · {vote.machine} · {vote.model}
                {vote.sure !== null && (vote.sure ? " · sure" : " · not sure")}
              </span>
              {items.has(vote.id) && vote.value === "no" && vote.explanation && (
                <span className="block break-words text-attention">{vote.explanation}</span>
              )}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}