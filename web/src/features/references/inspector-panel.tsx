/**
 * In the run inspector: the reference passages a cell's answer was given with
 * (§23). The passages themselves are in the prompt above.
 */
import { useQuery } from "@tanstack/react-query";
import { api, unwrap } from "@/api/client";
import { cellKey } from "@/features/run/inspector/useCellActions";
import type { InspectorPanelProps } from "@/shell/features";

export default function ReferencesInspectorPanel({ cell }: InspectorPanelProps) {
  const detail = useQuery({
    queryKey: [...cellKey(cell.id), cell.seq],
    queryFn: () =>
      unwrap(api.GET("/api/cells/{cell_id}", { params: { path: { cell_id: cell.id } } })),
  });

  const sources = detail.data?.sources ?? [];
  if (sources.length === 0) return null;

  return (
    <section aria-label="Sources" className="mt-3 grid gap-1.5 border-t border-line pt-2">
      <h3 className="text-[11px] font-medium text-muted">Sources</h3>
      <ol className="grid gap-1 text-[11px]">
        {sources.map((source, index) => (
          <li key={source} className="break-words">
            <span className="text-accent">[{index + 1}]</span> {source}
          </li>
        ))}
      </ol>
    </section>
  );
}
