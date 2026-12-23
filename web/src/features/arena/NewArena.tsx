/** The column, the contenders and the rows of a new arena (DESIGN §21). */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, unwrap } from "@/api/client";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Checkbox, Input } from "@/components/ui/input";
import { ColumnPicker } from "@/features/gold/ColumnPicker";
import type { Column, Gold } from "@/features/gold/data";
import type { Host, Project } from "@/features/projects/data";
import { assessMachines, knownModels } from "@/features/projects/machines";
import { formatCount } from "@/lib/format";
import { arenaKeys } from "./data";

/** Rows of a comparison without gold, to start with. */
const COMPARED = "20";

const counted = (n: number, noun: string) => `${formatCount(n)} ${noun}${n === 1 ? "" : "s"}`;

export function NewArena({
  project,
  columns,
  column,
  onColumn,
  hosts,
  gold,
}: {
  project: Project;
  columns: Column[];
  column: Column;
  onColumn: (columnId: string) => void;
  hosts: Host[];
  gold: Gold;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const known = knownModels(hosts, project.allowed_machines);
  const [picked, setPicked] = useState<string[] | null>(null);
  const models = picked ?? known.slice(0, 2);

  // The arena scores against the gold of the newest data that has any.
  const human = gold.arena?.human ?? 0;
  const agent = gold.arena?.agent ?? 0;
  const goldRows = human + agent;
  const [limited, setLimited] = useState(false);
  const [limit, setLimit] = useState(() => String(Math.min(10, goldRows)));
  const [compared, setCompared] = useState(COMPARED);

  const typed = goldRows > 0 ? limit : compared;
  const wanted = Number(typed);
  const asked = goldRows === 0 || limited;
  const valid = !asked || (typed.trim() !== "" && Number.isInteger(wanted) && wanted >= 1);
  const total = project.dataset?.row_count ?? 0;
  const rows = asked
    ? Math.min(valid ? wanted : 0, goldRows > 0 ? goldRows : total)
    : goldRows;

  const start = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/projects/{project_id}/arenas", {
          params: { path: { project_id: project.id } },
          body: {
            column_id: column.id,
            contenders: models.map((model) => ({ models: [model] })),
            rows: asked ? wanted : null,
          },
        }),
      ),
    onSuccess: async (report) => {
      queryClient.setQueryData(arenaKeys.one(report.id), report);
      await queryClient.invalidateQueries({ queryKey: arenaKeys.list(project.id) });
      void navigate(`/projects/${project.id}/arena/${report.id}`);
    },
  });

  const ready = models.length > 0 && valid;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (ready && !start.isPending) start.mutate();
  };
  const change = () => start.reset();

  return (
    <form
      onSubmit={submit}
      // Checked here: a count over the limit in the unchosen option must not block the button.
      noValidate
      aria-label="New comparison"
      className="grid max-w-3xl gap-3 rounded-lg border border-line bg-panel p-3"
    >
      <h2 className="font-sans font-semibold">New comparison</h2>
      <ColumnPicker
        columns={columns}
        value={column.id}
        onChange={(id) => {
          change();
          onColumn(id);
        }}
      />

      <fieldset className="grid gap-1">
        <legend className="mb-1 font-semibold">Models to compare</legend>
        {known.length === 0 && (
          <p className="text-attention">
            No model is known.{" "}
            <Link to="/fleet" className="underline">
              Add and probe a host in Fleet
            </Link>
            .
          </p>
        )}
        {known.map((tag) => {
          const usable = assessMachines(hosts, [tag], project.allowed_machines).filter(
            (m) => m.reason === null,
          );
          return (
            <div key={tag} className="flex flex-wrap items-baseline gap-x-2">
              <label className="flex items-center gap-2">
                <Checkbox
                  checked={models.includes(tag)}
                  onChange={(e) => {
                    change();
                    setPicked(
                      e.target.checked ? [...models, tag] : models.filter((m) => m !== tag),
                    );
                  }}
                />
                {tag}
              </label>
              <span className={usable.length > 0 ? "text-muted" : "text-attention"}>
                {usable.length > 0
                  ? usable.map((m) => m.label).join(", ")
                  : "no machine can take it now; it would wait"}
              </span>
            </div>
          );
        })}
      </fieldset>

      <fieldset className="grid gap-1">
        <legend className="mb-1 font-semibold">Rows</legend>
        {goldRows > 0 ? (
          <>
            <label className="flex items-center gap-2">
              <input
                type="radio"
                name="arena-rows"
                checked={!limited}
                onChange={() => setLimited(false)}
              />
              All {counted(goldRows, "labelled row")}
            </label>
            <label className="flex items-center gap-2">
              <input
                type="radio"
                name="arena-rows"
                checked={limited}
                onChange={() => setLimited(true)}
              />
              Only
              <Input
                type="number"
                min={1}
                max={goldRows}
                aria-label="Number of labelled rows"
                aria-invalid={!valid || undefined}
                className="w-20"
                value={limit}
                onFocus={() => setLimited(true)}
                onChange={(e) => setLimit(e.target.value)}
              />
              of them
            </label>
            <p className="text-muted">
              Scored against {counted(human, "label")} of yours
              {agent > 0 && (
                <span className="text-attention">
                  {" "}
                  and {counted(agent, "agent label")}. Agreement with an agent is not accuracy
                </span>
              )}
              .{" "}
              {gold.arena?.dataset_id !== gold.dataset_id &&
                "The labels are of an earlier data file; the comparison uses that file."}
            </p>
          </>
        ) : (
          <>
            <label className="flex items-center gap-2">
              Compare on
              <Input
                type="number"
                min={1}
                aria-label="Rows to compare"
                aria-invalid={!valid || undefined}
                className="w-20"
                value={compared}
                onChange={(e) => setCompared(e.target.value)}
              />
              rows
            </label>
            <p className="text-attention">
              No row is labelled, so nothing is scored: answers are only shown side by side.{" "}
              <Link to={`/projects/${project.id}/gold?column=${column.id}`} className="underline">
                Label rows
              </Link>{" "}
              to measure accuracy.
            </p>
          </>
        )}
      </fieldset>

      <InlineError error={start.error} />
      <div className="flex flex-wrap items-center justify-end gap-2">
        {ready && (
          <span className="mr-auto text-muted tabular-nums">
            {counted(models.length, "model")} on {counted(rows, "row")}
          </span>
        )}
        <Button type="submit" variant="primary" disabled={!ready || start.isPending}>
          {start.isPending ? "Starting…" : "Start the comparison"}
        </Button>
      </div>
    </form>
  );
}
