/** What the person should know before reading the grid. */
import { Link } from "react-router";
import type { StreamStatus } from "@/api/sse";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { CutOffNotice, type CutOffColumn } from "../CutOffNotice";

export function RunNotices({
  waiting,
  cutOff,
  projectId,
  stream,
  actionError,
  loadError,
  onRetry,
}: {
  waiting: string | null;
  cutOff: readonly CutOffColumn[];
  projectId: string;
  stream: StreamStatus | null;
  actionError: unknown;
  loadError: unknown;
  onRetry: () => void;
}) {
  return (
    <div className="grid border-line empty:hidden">
      {waiting !== null && (
        <p role="status" className="border-b border-line bg-attention-soft px-3 py-1 text-attention">
          ! Waiting: {waiting}
        </p>
      )}
      <CutOffNotice columns={cutOff} className="border-b border-line bg-attention-soft px-3 py-1">
        <Link to={`/projects/${projectId}/columns`} className="rounded underline underline-offset-2">
          Open columns
        </Link>
      </CutOffNotice>
      {stream === "retrying" && (
        <p role="status" className="border-b border-line px-3 py-1 text-muted">
          Live updates were interrupted. Reconnecting…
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
