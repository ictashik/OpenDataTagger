import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, unwrap } from "@/api/client";
import { QueryState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatCount } from "@/lib/format";

/**
 * The exact messages one row would send for the saved column (§7). The request
 * is a POST but writes nothing.
 */
export function PreviewPane({
  projectId,
  columnId,
  rowCount,
  version,
  stale,
}: {
  projectId: string;
  columnId: string;
  rowCount: number;
  /** Changes whenever anything the messages depend on was saved. */
  version: string;
  /** The editor holds changes the preview does not show. */
  stale: boolean;
}) {
  const [row, setRow] = useState(0);
  const rowIdx = Math.min(row, Math.max(0, rowCount - 1));
  const preview = useQuery({
    queryKey: ["projects", projectId, "preview", columnId, rowIdx, version],
    queryFn: () =>
      unwrap(
        api.POST("/api/projects/{project_id}/preview", {
          params: { path: { project_id: projectId } },
          body: { column_id: columnId, row_idx: rowIdx },
        }),
      ),
    placeholderData: keepPreviousData,
  });

  return (
    <div className="grid content-start gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-2">
          Row
          <Input
            type="number"
            min={1}
            max={rowCount}
            className="w-24"
            value={rowIdx + 1}
            onChange={(e) => setRow(Math.max(0, Math.floor(Number(e.target.value) || 1) - 1))}
          />
        </label>
        <span className="text-muted">of {formatCount(rowCount)}</span>
        <Button
          size="sm"
          aria-label="Previous row"
          disabled={rowIdx === 0}
          onClick={() => setRow(rowIdx - 1)}
        >
          ←
        </Button>
        <Button
          size="sm"
          aria-label="Next row"
          disabled={rowIdx >= rowCount - 1}
          onClick={() => setRow(rowIdx + 1)}
        >
          →
        </Button>
      </div>
      {stale && (
        <p className="text-attention">
          This shows the saved column. Save to see your changes here.
        </p>
      )}
      <QueryState query={preview}>
        {(data) => (
          <div className="grid gap-2">
            {data.would_skip === true && (
              <p className="rounded border border-line bg-panel p-2">
                The condition skips this row: no model is asked.
              </p>
            )}
            {data.missing.length > 0 && (
              <p className="text-muted">
                {data.missing.map((name) => `‹${name}›`).join(", ")}: not answered for this row yet.
                The run fills it in first.
              </p>
            )}
            {data.messages.map((message, index) => (
              <figure key={index} className="rounded border border-line bg-panel">
                <figcaption className="border-b border-line px-2 py-1 text-[11px] text-muted">
                  {message.role}
                </figcaption>
                <pre className="overflow-auto p-2 font-mono text-xs break-words whitespace-pre-wrap">
                  {message.content}
                </pre>
              </figure>
            ))}
            {/* A picture is asked for with the prompt alone. */}
            {Object.keys(data.schema ?? {}).length > 0 && (
              <details className="rounded border border-line bg-panel">
                <summary className="cursor-pointer px-2 py-1 text-[11px] text-muted">
                  answer schema
                </summary>
                <pre className="overflow-auto border-t border-line p-2 font-mono text-xs">
                  {JSON.stringify(data.schema, null, 2)}
                </pre>
              </details>
            )}
          </div>
        )}
      </QueryState>
    </div>
  );
}
