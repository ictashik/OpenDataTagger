/** In the column editor: how much gold this column has, and where to go. */
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { InlineError } from "@/components/states";
import { isImageSpec } from "@/features/images/spec";
import { projectQuery } from "@/features/projects/data";
import { formatCount } from "@/lib/format";
import type { ColumnPanelProps } from "@/shell/features";
import { bySource, goldQuery } from "./data";

export default function GoldColumnPanel({ projectId, column }: ColumnPanelProps) {
  const project = useQuery(projectQuery(projectId));
  const gold = useQuery({ ...goldQuery(projectId, column.id), enabled: !!project.data?.dataset });
  // Gold is for answers that can be compared; a picture has no right answer.
  if (!project.data?.dataset || isImageSpec(column.spec)) return null;
  const { human, agent } = bySource(gold.data?.labels ?? []);
  return (
    <section aria-label="Accuracy" className="mt-4 grid gap-1 border-t border-line pt-3">
      <h2 className="font-sans font-semibold">Accuracy</h2>
      <InlineError error={gold.error} />
      {gold.data && (
        <p className="text-muted tabular-nums">
          {human + agent === 0
            ? "No rows are labelled yet, so no model’s accuracy is known."
            : `${formatCount(human)} ${human === 1 ? "row" : "rows"} labelled by you` +
              (agent > 0 ? `, ${formatCount(agent)} by an agent.` : ".")}
        </p>
      )}
      <p className="flex gap-3">
        <Link to={`/projects/${projectId}/gold?column=${column.id}`} className="underline">
          Label rows
        </Link>
        <Link to={`/projects/${projectId}/arena?column=${column.id}`} className="underline">
          Compare models
        </Link>
      </p>
    </section>
  );
}
