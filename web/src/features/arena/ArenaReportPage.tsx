/** One arena: progress, the report, and using the winner (DESIGN §13, §21). */
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { Page } from "@/components/page";
import { QueryState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { columnsQuery } from "@/features/gold/data";
import { useProjectScreen } from "@/features/projects/data";
import { StartRunDialog } from "@/features/projects/StartRunDialog";
import { formatCount } from "@/lib/format";
import { Confusions } from "./Confusion";
import { Contenders } from "./Contenders";
import { arenaQuery, tooClose, type Contender } from "./data";
import { SideBySide } from "./SideBySide";

export default function ArenaReportPage() {
  const { projectId = "", arenaId = "" } = useParams();
  const project = useProjectScreen(projectId);
  const columns = useQuery(columnsQuery(projectId));
  const [using, setUsing] = useState<Contender | null>(null);
  const arena = useQuery({
    ...arenaQuery(arenaId),
    refetchInterval: (query) => (query.state.data && !query.state.data.finished ? 1_500 : false),
  });
  const columnCount = columns.data?.filter((c) => !c.archived).length ?? 0;
  const pictures = arena.data?.contenders.some((c) => c.image_model) ?? false;

  return (
    <Page
      title={arena.data ? `Arena: ${arena.data.column}` : "Arena"}
      actions={
        <>
          <Button asChild variant="ghost">
            <Link to={`/projects/${projectId}/arena`}>All comparisons</Link>
          </Button>
          {arena.data && !pictures && (
            <Button asChild>
              <Link to={`/projects/${projectId}/gold?column=${arena.data.column_id}`}>
                Label rows
              </Link>
            </Button>
          )}
        </>
      }
    >
      <QueryState query={arena}>
        {(report) => (
          <div className="grid min-w-0 gap-5">
            <div className="grid gap-1">
              <p className="text-muted tabular-nums" aria-live="polite">
                {formatCount(report.contenders.length)} models on {formatCount(report.rows)} rows ·{" "}
                {report.finished ? "finished" : "not finished yet"}
              </p>
              {report.comparison && (
                <p className="text-attention">
                  {pictures
                    ? "Pictures are not scored: compare them below. The column is not changed."
                    : "No row here is labelled, so nothing is scored: compare the answers below," +
                      " or label rows and start again to measure accuracy."}
                </p>
              )}
              {report.agent_gold > 0 && (
                <p className="text-attention">
                  {formatCount(report.agent_gold)} of the right answers were written by an agent.
                  Agreement with them is not accuracy.
                </p>
              )}
              {!report.comparison && report.finished && tooClose(report) && (
                <p className="max-w-[80ch] font-sans">
                  The 95% intervals of the two best overlap: these rows cannot tell them apart.
                  Label more rows to be sure.
                </p>
              )}
              {columnCount > 1 && !pictures && (
                <p className="max-w-[80ch] font-sans text-muted">
                  A run fills all {columnCount} output columns with the model you use; this compares
                  them on {report.column} only.
                </p>
              )}
            </div>
            <Contenders
              report={report}
              currentVersion={
                columns.data?.find((c) => c.id === report.column_id && !c.archived)?.version_id ??
                null
              }
              onUse={setUsing}
            />
            <Confusions report={report} />
            <SideBySide report={report} />
          </div>
        )}
      </QueryState>
      {project.data && (
        <StartRunDialog
          project={project.data}
          open={using ? "full" : null}
          models={using?.models}
          onClose={() => setUsing(null)}
        />
      )}
    </Page>
  );
}
