import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, unwrap } from "@/api/client";
import { InlineError, QueryState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Checkbox, Input } from "@/components/ui/input";
import { formatCount } from "@/lib/format";
import { keys, type Host, type Project } from "./data";
import { assessMachines, knownModels } from "./machines";

const DEFAULT_SAMPLE = 10;

function Choices({
  project,
  hosts,
  sample: startAsSample,
  initialModels,
  onDone,
}: {
  project: Project;
  hosts: Host[];
  sample: boolean;
  initialModels?: readonly string[];
  onDone: () => void;
}) {
  const served = knownModels(hosts, project.allowed_machines);
  // A model asked for stays in the list even when no machine lists it now.
  const known = [...served, ...(initialModels ?? []).filter((tag) => !served.includes(tag))];
  const [picked, setPicked] = useState<string[] | null>(() =>
    initialModels ? [...initialModels] : null,
  );
  const [sample, setSample] = useState(startAsSample);
  const [rows, setRows] = useState(String(DEFAULT_SAMPLE));
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const models = picked ?? known.slice(0, 1);
  const machines = assessMachines(hosts, models, project.allowed_machines);
  const used = machines.filter((m) => m.reason === null);
  const unprobed = hosts.filter((h) => h.machines.length === 0);
  const total = project.dataset?.row_count ?? 0;
  const wanted = Number(rows);
  const rowsValid = !sample || (Number.isInteger(wanted) && wanted >= 1);
  const runRows = sample ? Math.min(wanted || 0, total) : total;
  const blocker = !project.dataset
    ? "The project has no data yet."
    : project.column_count === 0
      ? "Add an output column first."
      : null;

  const start = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/projects/{project_id}/runs", {
          params: { path: { project_id: project.id } },
          body: { models, sample_rows: sample ? wanted : null, priority: 0 },
        }),
      ),
    onSuccess: async (run) => {
      await queryClient.invalidateQueries({ queryKey: keys.projects });
      onDone();
      void navigate(`/runs/${run.id}`);
    },
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!blocker && models.length > 0 && rowsValid) start.mutate();
  };

  return (
    <form onSubmit={submit} className="grid gap-3">
      <fieldset className="grid gap-1">
        <legend className="mb-1 font-semibold">Rows</legend>
        <label className="flex items-center gap-2">
          <input type="radio" name="rows" checked={!sample} onChange={() => setSample(false)} />
          All {formatCount(total)} rows
        </label>
        <label className="flex items-center gap-2">
          <input type="radio" name="rows" checked={sample} onChange={() => setSample(true)} />A
          sample of the first
          <Input
            type="number"
            min={1}
            aria-label="Sample rows"
            aria-invalid={!rowsValid || undefined}
            className="w-20"
            value={rows}
            onFocus={() => setSample(true)}
            onChange={(e) => setRows(e.target.value)}
          />
          rows
        </label>
      </fieldset>

      <fieldset className="grid gap-1">
        <legend className="mb-1 font-semibold">Models</legend>
        {known.length === 0 && (
          <p className="text-attention">
            No model is known.{" "}
            <Link to="/fleet" className="underline">
              Add and probe a host in Fleet
            </Link>
            .
          </p>
        )}
        {known.map((tag) => (
          <label key={tag} className="flex items-center gap-2">
            <Checkbox
              checked={models.includes(tag)}
              onChange={(e) =>
                setPicked(
                  e.target.checked ? [...models, tag] : models.filter((model) => model !== tag),
                )
              }
            />
            {tag}
          </label>
        ))}
      </fieldset>

      <section aria-label="Machines" className="grid gap-1">
        <h3 className="font-semibold">Machines</h3>
        {hosts.length === 0 && <p className="text-muted">None yet.</p>}
        <ul className="grid gap-1">
          {machines.map((m) => (
            <li key={m.id} className="flex flex-wrap items-baseline gap-x-2">
              <span aria-hidden className={m.reason ? "text-muted" : "text-accent"}>
                {m.reason ? "○" : "✓"}
              </span>
              <span className={m.reason ? "text-muted" : "font-semibold"}>{m.label}</span>
              <span className="text-muted">{m.reason ?? "will be used"}</span>
            </li>
          ))}
          {unprobed.map((host) => (
            <li key={host.id} className="text-muted">
              ○ {host.name}: never answered a probe
            </li>
          ))}
        </ul>
        {models.length > 0 && used.length === 0 && (
          <p className="text-attention">
            No machine can take this now. The run will wait until one can.{" "}
            <Link to="/fleet" className="underline">
              Open Fleet
            </Link>{" "}
            to trust or resume a machine.
          </p>
        )}
      </section>

      {blocker && <p className="text-attention">{blocker}</p>}
      <InlineError error={start.error} />
      <div className="flex items-center justify-end gap-2">
        {!blocker && rowsValid && (
          <span className="mr-auto text-muted tabular-nums">
            {formatCount(runRows * project.column_count)} cells
          </span>
        )}
        <Button onClick={onDone}>Cancel</Button>
        <Button
          type="submit"
          variant="primary"
          disabled={!!blocker || models.length === 0 || !rowsValid || start.isPending}
        >
          {start.isPending ? "Starting…" : sample ? "Run the sample" : "Start the run"}
        </Button>
      </div>
    </form>
  );
}

function Body(props: {
  project: Project;
  sample: boolean;
  initialModels?: readonly string[];
  onDone: () => void;
}) {
  const hosts = useQuery({
    queryKey: keys.hosts,
    queryFn: () => unwrap(api.GET("/api/hosts")),
    refetchOnMount: "always",
  });
  return <QueryState query={hosts}>{(list) => <Choices hosts={list} {...props} />}</QueryState>;
}

/** `open`: null is closed, "sample" starts with a sample chosen. */
export function StartRunDialog({
  project,
  open,
  onClose,
  models,
}: {
  project: Project;
  open: "full" | "sample" | null;
  onClose: () => void;
  /** Chosen when the dialog opens (the Arena's "Use this model"). */
  models?: readonly string[];
}) {
  return (
    <Dialog open={open !== null} onOpenChange={(next) => !next && onClose()}>
      <DialogContent
        title="Start a run"
        description="The columns are frozen as they are saved now."
      >
        {open && (
          <Body
            project={project}
            sample={open === "sample"}
            initialModels={models}
            onDone={onClose}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}
