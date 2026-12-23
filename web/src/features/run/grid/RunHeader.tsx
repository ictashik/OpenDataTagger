/** Status, progress, rate, ETA and pause/stop/retry, shown in the top bar. */
import { Link, useSearchParams } from "react-router";
import { ProgressBar } from "@/components/progress-bar";
import { TopBarContent, useShellProject } from "@/components/shell-slots";
import { StatusBadge } from "@/components/status-badge";
import { Button } from "@/components/ui/button";
import { useCommands, type Command } from "@/features/palette/registry";
import { formatCount, formatDuration } from "@/lib/format";
import { useRunView } from "../context";
import { ExportDialog } from "./ExportDialog";
import { FILTERS } from "./GridToolbar";
import { availableActions, type RunAction } from "./live";
import type { RunSummary } from "./queries";
import { StopDialog } from "./StopDialog";

const PALETTE_LABEL: Partial<Record<RunAction, string>> = {
  pause: "Pause run",
  stop: "Stop run…",
  "retry-failed": "Retry failed cells",
};

export function actionLabel(action: RunAction, run: RunSummary): string {
  if (action === "resume" && run.status === "waiting") return "Retry now";
  if (action === "resume" && run.status === "draft") return "Finish preparing";
  return { pause: "Pause", resume: "Resume", stop: "Stop", "retry-failed": "Retry failed" }[action];
}

function pace(run: RunSummary): string {
  if (run.status !== "running") return "";
  const left = run.eta_seconds === null ? "" : ` · ~${formatDuration(run.eta_seconds)}`;
  return `${formatCount(Math.round(run.rate_per_min))} cells/min${left}`;
}

export function RunHeader() {
  const { live } = useRunView();
  const { summary: run, act, acting } = live;
  useShellProject(
    run
      ? { id: run.project_id, name: run.project_name, reviewCount: run.needs_review }
      : null,
  );
  const [, setParams] = useSearchParams();
  const runControls: Command[] = run
    ? [
        ...availableActions(run).map((action) => ({
          id: action,
          group: `Run ${run.number}`,
          label: PALETTE_LABEL[action] ?? actionLabel(action, run),
          keys: action === "pause" ? "Space" : undefined,
          run: () => (action === "stop" ? live.setConfirmingStop(true) : act(action)),
        })),
        {
          id: "export",
          group: `Run ${run.number}`,
          label: "Export run",
          run: () => live.setExporting(true),
        },
        ...FILTERS.map(({ id, label }) => ({
          id: `filter-${id}`,
          group: "Filter",
          label: `Show ${label.toLowerCase()} rows`,
          run: () => setParams(id === "all" ? {} : { filter: id }, { replace: true }),
        })),
      ]
    : [];
  useCommands(runControls);
  if (!run) return null;

  const { total, done, skipped, failed, cancelled, blocked } = run.counts;
  const answered = done + skipped;
  const actions = availableActions(run);
  return (
    <>
      <TopBarContent>
        <span className="text-muted">run {run.number}</span>
        <StatusBadge kind="run" status={run.status} />
        <ProgressBar
          label="Run progress"
          className="hidden w-16 xl:flex 2xl:w-28"
          total={total}
          segments={[
            { value: answered, tone: "ok" },
            { value: failed, tone: "failed" },
            { value: cancelled, tone: "muted" },
          ]}
        />
        <span>
          {formatCount(answered)} / {formatCount(total)} cells
        </span>
        <span className="text-muted" title="Rate and time left">
          {pace(run)}
        </span>
        {/* Kept together: when the bar is full they take the next line as one. */}
        <span className="ml-auto flex flex-wrap items-center justify-end gap-2">
          {run.needs_review > 0 && (
            <Link to="?filter=flagged" replace className="rounded-full text-attention">
              {formatCount(run.needs_review)} to review
            </Link>
          )}
          {blocked > 0 && (
            <Link to="?filter=blocked" replace className="rounded-full text-attention">
              {formatCount(blocked)} blocked
            </Link>
          )}
          {failed > 0 && (
            <Link to="?filter=failed" replace className="rounded-full text-failed">
              {formatCount(failed)} failed
            </Link>
          )}
          <Button size="sm" variant="ghost" onClick={() => live.setExporting(true)}>
            Export
          </Button>
          {actions.map((action) => (
            <Button
              key={action}
              size="sm"
              variant={action === "stop" ? "danger" : action === "resume" ? "primary" : "default"}
              disabled={acting}
              kbd={action === "pause" ? "space" : undefined}
              onClick={() => (action === "stop" ? live.setConfirmingStop(true) : act(action))}
            >
              {actionLabel(action, run)}
            </Button>
          ))}
        </span>
      </TopBarContent>
      <StopDialog
        open={live.confirmingStop}
        onOpenChange={live.setConfirmingStop}
        onStop={() => act("stop")}
      />
      <ExportDialog runId={run.id} open={live.exporting} onOpenChange={live.setExporting} />
    </>
  );
}
