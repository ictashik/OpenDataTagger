/**
 * In the run inspector, under an image cell: how its picture was made. A column
 * that makes text shows nothing here.
 */
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { InlineError } from "@/components/states";
import { runColumnsQuery } from "@/features/run/grid/queries";
import type { InspectorPanelProps } from "@/shell/features";
import { cellImagesQuery } from "./data";
import { promptOf, settingsOf } from "./params";
import { isImageSpec } from "./spec";

export default function ImagesInspectorPanel({ projectId, runId, cell }: InspectorPanelProps) {
  const columns = useQuery(runColumnsQuery(runId));
  const image = isImageSpec(columns.data?.outputs.find((c) => c.id === cell.column_id)?.spec);
  const query = useQuery({ ...cellImagesQuery(cell.id, cell.seq), enabled: image });
  const item = query.data;
  if (!image) return null;
  if (query.isError) return <InlineError error={query.error} />;
  if (!item) return null;
  const made = item.images.find((i) => i.id === item.shown) ?? item.images.at(-1);
  return (
    <section aria-label="Picture details" className="mt-3 grid gap-1.5 border-t border-line pt-2">
      {made && (
        <>
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-[11px]">
            <dt className="text-muted">seed</dt>
            <dd>{made.seed}</dd>
            {settingsOf(made.params).map(([name, value]) => (
              <div key={name} className="contents">
                <dt className="text-muted">{name}</dt>
                <dd className="break-words">{value}</dd>
              </div>
            ))}
            <dt className="text-muted">file</dt>
            <dd className="break-all">{made.file}</dd>
          </dl>
          <details>
            <summary>Prompt sent</summary>
            <pre className="mt-1 rounded-md border border-line bg-bg p-2 text-[11px] break-words whitespace-pre-wrap">
              {promptOf(made.params)}
            </pre>
          </details>
        </>
      )}
      <Link to={`/projects/${projectId}/gallery?run=${runId}`} className="underline">
        Open this run in the gallery
      </Link>
    </section>
  );
}
