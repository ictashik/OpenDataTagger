/** What the person should know before reading the grid. */
import type { StreamStatus } from "@/api/sse";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";

export function RunNotices({
  waiting,
  stream,
  actionError,
  loadError,
  onRetry,
  dataReplaced,
}: {
  waiting: string | null;
  stream: StreamStatus | null;
  actionError: unknown;
  loadError: unknown;
  onRetry: () => void;
  dataReplaced: boolean;
}) {
  return (
    <div className="grid border-line empty:hidden">
      {waiting !== null && (
        <p role="status" className="border-b border-line bg-attention-soft px-3 py-1 text-attention">
          ! Waiting: {waiting}
        </p>
      )}
      {stream === "retrying" && (
        <p role="status" className="border-b border-line px-3 py-1 text-muted">
          Live updates were interrupted. Reconnecting…
        </p>
      )}
      {dataReplaced && (
        <p role="note" className="border-b border-line px-3 py-1 text-attention">
          ! A new file was uploaded after this run started. The input columns show the new file.
        </p>
      )}
      {Boolean(actionError) && (
        <div className="border-b border-line px-3 py-1">
          <InlineError error={actionError} />
        </div>
      )}
      {Boolean(loadError) && (
        <div className="flex items-center gap-3 border-b border-line px-3 py-1">
          <InlineError error={loadError} />
          <Button size="sm" onClick={onRetry}>
            Try again
          </Button>
        </div>
      )}
    </div>
  );
}
