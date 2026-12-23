import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, unwrap } from "@/api/client";
import { InlineError, QueryState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Checkbox, Input } from "@/components/ui/input";
import { formatCount } from "@/lib/format";
import { isImageSpec } from "@/features/images/spec";
import { roleInWords } from "@/features/quality/flag-in-words";
import { startAfter } from "@/features/schedule/hours";
import { StartAt } from "@/features/schedule/StartAt";
import { keys, type Host, type Project } from "./data";
import { knownModels } from "./machines";

const DEFAULT_SAMPLE = 10;
/** The largest seed the server takes (§5 Sampling). */
const MAX_SEED = 2 ** 31 - 1;

function Choices({
  project,
  hosts,
  sample: startAsSample,
  sampleRows,
  initialModels,
  onStarted,
  onDone,
}: {
  project: Project;
  hosts: Host[];
  sample: boolean;
  sampleRows?: number;
  initialModels?: readonly string[];
  onStarted?: (runId: string) => void;
  onDone: () => void;
}) {
  const served = knownModels(hosts, project.allowed_machines);
  // A model asked for stays in the list even when no machine lists it now.
  const known = [...served, ...(initialModels ?? []).filter((tag) => !served.includes(tag))];
  const [picked, setPicked] = useState<string[] | null>(() =>
    initialModels ? [...initialModels] : null,
  );
  const [sample, setSample] = useState(startAsSample);
  const [rows, setRows] = useState(String(sampleRows ?? DEFAULT_SAMPLE));
  const [random, setRandom] = useState(false);
  const [seed, setSeed] = useState("");
  const [at, setAt] = useState<string | null>(null);
  // null: every column, which is what a run takes unless it is told otherwise.
  const [chosenColumns, setChosenColumns] = useState<string[] | null>(null);
  const when = startAfter(at);
  const later = when.start ? { start_after: when.start } : {};
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  // A column that makes images has its own model: with nothing else to answer,
  // the run is asked for none.
  const columns = useQuery({
    queryKey: keys.columns(project.id),
    queryFn: () =>
      unwrap(
        api.GET("/api/projects/{project_id}/columns", {
          params: { path: { project_id: project.id } },
        }),
      ),
  });
  const all = columns.data ?? [];
  const picks = all.filter((c) => chosenColumns?.includes(c.id) ?? true).map((c) => c.id);
  const subset = picks.length < all.length;
  const noColumn = all.length > 0 && picks.length === 0;
  const columnIds = subset ? { column_ids: picks } : {};
  const models = picked ?? known.slice(0, 1);
  // What the picked columns depend on is the server's to say, and it needs a
  // model to say it: only a run of every column, all images, is asked without.
  const everyPictured = all.length > 0 && all.every((c) => isImageSpec(c.spec));
  const askedModels = !subset && everyPictured ? [] : models;
  const total = project.dataset?.row_count ?? 0;
  const wanted = Number(rows);
  const rowsValid = !sample || (Number.isInteger(wanted) && wanted >= 1);
  const givenSeed = seed.trim();
  const seedValid =
    !sample ||
    !random ||
    givenSeed === "" ||
    (/^\d+$/.test(givenSeed) && Number(givenSeed) <= MAX_SEED);
  // Without a seed the server draws one and the run keeps it (§5 Sampling).
  const whichRows = {
    sample_rows: sample ? wanted : null,
    ...(sample && random
      ? {
          sample_mode: "random" as const,
          ...(givenSeed && { sample_seed: Number(givenSeed) }),
        }
      : {}),
  };
  const runRows = sample ? Math.min(wanted || 0, total) : total;
  const blocker = !project.dataset
    ? "The project has no data yet."
    : project.column_count === 0
      ? "Add an output column first."
      : noColumn
        ? "Choose at least one column."
        : null;

  // What the run would do, from the server (T36): the machine rule is the
  // engine's alone now (I4), so the dialog asks instead of repeating it. Under
  // keys.project, so saving a column's quality (which invalidates it) refreshes.
  const preview = useQuery({
    queryKey: [
      ...keys.project(project.id),
      "run-preview",
      askedModels.join(","),
      whichRows,
      when.start,
      columnIds.column_ids?.join(",") ?? null,
    ],
    queryFn: () =>
      unwrap(
        api.POST("/api/projects/{project_id}/runs/preview", {
          params: { path: { project_id: project.id } },
          body: {
            models: askedModels,
            ...whichRows,
            priority: 0,
            ...columnIds,
            ...later,
          },
        }),
      ),
    placeholderData: keepPreviousData,
    enabled:
      (models.length > 0 || everyPictured || subset) &&
      rowsValid &&
      seedValid &&
      !blocker &&
      !when.problem,
  });

  // Columns the run takes although they were not picked, and who needs them.
  const added = new Map(
    (noColumn ? [] : (preview.data?.added ?? []))
      .filter((a) => !picks.includes(a.column_id))
      .map((a) => [a.column_id, a.needed_by]),
  );
  const running = all.filter((c) => picks.includes(c.id) || added.has(c.id));
  const pictured = running.filter((c) => isImageSpec(c.spec)).length;
  const onlyImages = pictured > 0 && pictured === running.length;
  const chosen = onlyImages || models.length > 0;
  // Nothing is started before what was added to the choice has been shown.
  const unseen = subset && (!preview.data || preview.isPlaceholderData);
  const ready = !blocker && chosen && rowsValid && seedValid && !when.problem && !unseen;

  const start = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/projects/{project_id}/runs", {
          params: { path: { project_id: project.id } },
          body: {
            models: onlyImages ? [] : models,
            ...whichRows,
            priority: 0,
            ...columnIds,
            ...later,
          },
        }),
      ),
    onSuccess: async (run) => {
      await queryClient.invalidateQueries({ queryKey: keys.projects });
      onDone();
      if (onStarted) onStarted(run.id);
      else void navigate(`/runs/${run.id}`);
    },
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (ready) start.mutate();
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
          <input type="radio" name="rows" checked={sample} onChange={() => setSample(true)} />
          A sample of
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
        {sample && (
          <div role="group" aria-label="Which rows" className="grid gap-1 pl-5">
            <label className="flex items-center gap-2">
              <input
                type="radio"
                name="which-rows"
                checked={!random}
                onChange={() => setRandom(false)}
              />
              The first rows
            </label>
            <label className="flex items-center gap-2">
              <input
                type="radio"
                name="which-rows"
                checked={random}
                onChange={() => setRandom(true)}
              />
              Rows picked at random
            </label>
            {random && (
              <>
                <label className="flex items-center gap-2 pl-5">
                  Seed
                  <Input
                    inputMode="numeric"
                    aria-invalid={!seedValid || undefined}
                    aria-describedby="seed-help"
                    className="w-32"
                    value={seed}
                    onChange={(e) => setSeed(e.target.value)}
                  />
                </label>
                <p id="seed-help" className="pl-5 text-muted">
                  {seedValid
                    ? "Leave empty for new rows. An earlier run’s seed and row count take its rows again."
                    : `A seed is a whole number from 0 to ${MAX_SEED}.`}
                </p>
              </>
            )}
          </div>
        )}
      </fieldset>

      {all.length > 1 && (
        <fieldset className="grid gap-1">
          <legend className="mb-1 font-semibold">Columns</legend>
          <div className="grid max-h-40 gap-1 overflow-y-auto">
            {all.map((column) => {
              const neededBy = added.get(column.id);
              return (
                <label key={column.id} className="flex flex-wrap items-center gap-x-2">
                  {/* One that is needed stays ticked, and stays in the tab order. */}
                  <Checkbox
                    checked={picks.includes(column.id) || !!neededBy}
                    aria-disabled={!!neededBy || undefined}
                    onChange={(e) => {
                      if (neededBy) return;
                      setChosenColumns(
                        e.target.checked
                          ? [...picks, column.id]
                          : picks.filter((id) => id !== column.id),
                      );
                    }}
                  />
                  {column.name}
                  {neededBy && (
                    <span className="text-muted">added: needed by {neededBy.join(", ")}</span>
                  )}
                </label>
              );
            })}
          </div>
          {added.size > 0 && (
            <p className="text-[11px] text-muted">
              A column runs with those it reads. To leave one out, leave out the columns that need
              it too, or change what they see on the Columns page.
            </p>
          )}
        </fieldset>
      )}

      {onlyImages ? (
        <p className="text-muted">
          Every column makes images with the model set in the column: no chat model is needed.
        </p>
      ) : (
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
      )}

      <StartAt value={at} problem={when.problem} onChange={setAt} />

      <section aria-label="Machines" className="grid gap-1">
        <h3 className="font-semibold">Machines</h3>
        {preview.data ? (
          <>
            <ul className="grid gap-1">
              {preview.data.machines.map((m) => (
                <li key={m.machine_id} className="flex flex-wrap items-baseline gap-x-2">
                  <span aria-hidden className={m.reason ? "text-muted" : "text-accent"}>
                    {m.reason ? "○" : "✓"}
                  </span>
                  <span className={m.reason ? "text-muted" : "font-semibold"}>{m.label}</span>
                  <span className="text-muted">{m.reason ?? "will be used"}</span>
                </li>
              ))}
              {preview.data.unprobed_hosts.map((name) => (
                <li key={name} className="text-muted">
                  ○ {name}: never answered a probe
                </li>
              ))}
            </ul>
            {preview.data.wait_reason && (
              <p className="text-attention">
                The run will wait: {preview.data.wait_reason}.
                {/* A start time alone asks for nothing on Fleet. */}
                {(at === null || preview.data.wait_reason.includes("; and then ")) && (
                  <>
                    {" "}
                    <Link to="/fleet" className="underline">
                      Open Fleet
                    </Link>
                    .
                  </>
                )}
              </p>
            )}
            {(pictured > 0 || preview.data.needs.some((need) => need.role !== "answer")) && (
              <div className="grid gap-1">
                <h3 className="font-semibold">Models each column needs</h3>
                <ul className="grid gap-1">
                  {preview.data.needs.map((need) => (
                    <li key={`${need.column}:${need.role}`} className="text-[11px]">
                      {need.column},{" "}
                      {columns.data?.some((c) => c.name === need.column && isImageSpec(c.spec))
                        ? "the image model"
                        : roleInWords(need.role)}
                      :{" "}
                      {need.models.join(" or ") || "none"}:{" "}
                      {need.machines.join(", ") || "no machine has it; the run will wait"}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        ) : hosts.length === 0 ? (
          <p className="text-muted">None yet.</p>
        ) : (
          <p className="text-muted">
            {!chosen
              ? "Choose a model to see which machines would take the run."
              : "Checking…"}
          </p>
        )}
      </section>

      {blocker && <p className="text-attention">{blocker}</p>}
      <InlineError error={preview.error} />
      <InlineError error={start.error} />
      <div className="flex items-center justify-end gap-2">
        {!blocker && rowsValid && (
          <span className="mr-auto text-muted tabular-nums">
            {formatCount(
              preview.data?.cells ?? runRows * (subset ? running.length : project.column_count),
            )}{" "}
            cells
          </span>
        )}
        <Button onClick={onDone}>Cancel</Button>
        <Button
          type="submit"
          variant="primary"
          disabled={!ready || start.isPending}
        >
          {start.isPending
            ? "Starting…"
            : at !== null
              ? "Schedule it"
              : sample
                ? "Run the sample"
                : "Start the run"}
        </Button>
      </div>
    </form>
  );
}

function Body(props: {
  project: Project;
  sample: boolean;
  sampleRows?: number;
  initialModels?: readonly string[];
  onStarted?: (runId: string) => void;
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
  sampleRows,
  onStarted,
}: {
  project: Project;
  open: "full" | "sample" | null;
  onClose: () => void;
  /** Chosen when the dialog opens (the Arena's "Use this model"). */
  models?: readonly string[];
  /** How many rows a sample starts with. */
  sampleRows?: number;
  /** Stays on the screen with the new run instead of opening it. */
  onStarted?: (runId: string) => void;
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
            sampleRows={sampleRows}
            initialModels={models}
            onStarted={onStarted}
            onDone={onClose}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}
