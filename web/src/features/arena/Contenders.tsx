/** One line per contender: progress, the scores, the cost, and "Use this model". */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";
import { api, unwrap } from "@/api/client";
import { ProgressBar } from "@/components/progress-bar";
import { InlineError } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/table";
import { Button } from "@/components/ui/button";
import { formatCount, formatDuration } from "@/lib/format";
import {
  arenaKeys,
  interval,
  over,
  percentage,
  seconds,
  type Contender,
  type Report,
  type Score,
} from "./data";

function Progress({ report, contender }: { report: Report; contender: Contender }) {
  const queryClient = useQueryClient();
  const control = useMutation({
    mutationFn: (action: "stop" | "resume" | "retry-failed") => {
      const params = { path: { run_id: contender.run_id } };
      return unwrap<unknown>(
        action === "stop"
          ? api.POST("/api/runs/{run_id}/stop", { params })
          : action === "resume"
            ? api.POST("/api/runs/{run_id}/resume", { params })
            : api.POST("/api/runs/{run_id}/retry-failed", { params }),
      );
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: arenaKeys.one(report.id) }),
  });
  const { status, done, failed, total } = contender;
  return (
    <div className="grid justify-items-start gap-1">
      <StatusBadge kind="run" status={status} />
      <span className="text-muted tabular-nums">
        {formatCount(done)} of {formatCount(total)} rows
        {failed > 0 && <span className="text-failed"> · {formatCount(failed)} failed</span>}
      </span>
      {!over(status) && (
        <ProgressBar
          label={`${contender.label} progress`}
          total={total}
          segments={[
            { value: done, tone: "ok" },
            { value: failed, tone: "failed" },
          ]}
          className="w-28"
        />
      )}
      {status === "waiting" && contender.wait_reason && (
        <p className="max-w-[30ch] font-sans text-attention">
          {contender.wait_reason}{" "}
          <Link to="/fleet" className="underline">
            Open Fleet
          </Link>
        </p>
      )}
      <div className="flex gap-1">
        {status === "paused" && (
          <Button size="sm" disabled={control.isPending} onClick={() => control.mutate("resume")}>
            Resume
          </Button>
        )}
        {!over(status) && (
          <Button size="sm" disabled={control.isPending} onClick={() => control.mutate("stop")}>
            Stop
          </Button>
        )}
        {over(status) && failed > 0 && (
          <Button
            size="sm"
            disabled={control.isPending}
            onClick={() => control.mutate("retry-failed")}
          >
            Retry failed
          </Button>
        )}
      </div>
      <InlineError error={control.error} />
    </div>
  );
}

/**
 * Shown once the contender is over: until then the rows still to come would
 * count as wrong.
 */
function Scored({ score, early }: { score: Score | null; early: boolean }) {
  if (!score) return <span className="text-muted">—</span>;
  if (early) return <span className="text-muted">when it finishes</span>;
  return (
    <div className="grid gap-px">
      <span className="text-sm font-semibold">{percentage(score.accuracy)}</span>
      <span className="text-muted">{interval(score.interval)}</span>
      {score.confusion !== null && (
        <span className="text-muted" title="Cohen’s κ: agreement beyond chance">
          κ {score.kappa === null ? "undefined" : score.kappa.toFixed(2)}
        </span>
      )}
      {score.mae !== null && (
        <span className="text-muted">mean error {Number(score.mae.toPrecision(3))}</span>
      )}
      {score.flagged > 0 && (
        <span className="text-attention">
          {formatCount(score.flagged)} flagged; {percentage(score.accuracy_unflagged)} on the rest
        </span>
      )}
    </div>
  );
}

export function Contenders({
  report,
  currentVersion,
  onUse,
}: {
  report: Report;
  /** The column's version now; null when the column was removed. */
  currentVersion: string | null;
  onUse: (contender: Contender) => void;
}) {
  const sources = [
    ...(report.human_gold > 0
      ? [{ key: "human" as const, title: `Accuracy (${formatCount(report.human_gold)} yours)` }]
      : []),
    ...(report.agent_gold > 0
      ? [
          {
            key: "agent" as const,
            title: `Agrees with agent (${formatCount(report.agent_gold)})`,
          },
        ]
      : []),
  ];
  // Pictures are compared, not adopted from here: the column names its model.
  const pictures = report.contenders.some((c) => c.image_model);
  return (
    <Table aria-label="Contenders">
      <THead>
        <Tr>
          <Th>{pictures ? "Image model" : "Model"}</Th>
          <Th>State</Th>
          {sources.map((source) => (
            <Th key={source.key} numeric>
              {source.title}
            </Th>
          ))}
          <Th numeric>Per row</Th>
          <Th numeric>All {formatCount(report.dataset_rows)} rows</Th>
          {!pictures && (
            <Th>
              <span className="sr-only">Actions</span>
            </Th>
          )}
        </Tr>
      </THead>
      <TBody className="tabular-nums">
        {report.contenders.map((contender, index) => {
          const best = !report.comparison && report.finished && index === 0;
          return (
            <Tr key={contender.run_id}>
              <Td>
                <span className="font-semibold">{contender.label}</span>
                <Link
                  to={`/runs/${contender.run_id}`}
                  aria-label={`Cells of ${contender.label}`}
                  className="ml-2 rounded text-muted underline underline-offset-2"
                >
                  cells
                </Link>
                {contender.label !== (contender.image_model ?? contender.models.join("+")) && (
                  <span className="block text-muted">
                    {contender.image_model ?? contender.models.join(", ")}
                  </span>
                )}
                {best && <span className="block text-accent">✓ best score</span>}
                {currentVersion !== null && contender.column_version_id !== currentVersion && (
                  <span className="block max-w-[24ch] font-sans text-attention">
                    Scored with an older prompt (version {contender.version}); a new run uses the
                    current one.
                  </span>
                )}
              </Td>
              <Td>
                <Progress report={report} contender={contender} />
              </Td>
              {sources.map((source) => (
                <Td key={source.key} numeric>
                  <Scored score={contender[source.key]} early={!over(contender.status)} />
                </Td>
              ))}
              <Td numeric>
                {seconds(contender.seconds_per_cell)}
                {contender.tokens_per_cell !== null && (
                  <span className="block text-muted">
                    {formatCount(Math.round(contender.tokens_per_cell))} tokens
                  </span>
                )}
              </Td>
              <Td numeric>
                {contender.projected_seconds === null
                  ? "—"
                  : formatDuration(contender.projected_seconds)}
              </Td>
              {!pictures && (
                <Td>
                  <Button
                    size="sm"
                    variant={best ? "primary" : "default"}
                    onClick={() => onUse(contender)}
                  >
                    Use this model
                  </Button>
                </Td>
              )}
            </Tr>
          );
        })}
      </TBody>
    </Table>
  );
}
