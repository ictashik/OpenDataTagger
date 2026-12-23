/**
 * How often each answer occurs, per output column of the run on screen (v1's
 * analytics). Closed until asked for; while open it follows the run.
 */
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Link } from "react-router";
import { api, unwrap, type components } from "@/api/client";
import { InlineError, QueryState } from "@/components/states";
import { isImageSpec } from "@/features/images/spec";
import { useCommands } from "@/features/palette/registry";
import { useRunView } from "@/features/run/context";
import { runColumnsQuery } from "@/features/run/grid/queries";
import { useThrottled } from "@/features/run/grid/useThrottled";
import { formatCount, percent } from "@/lib/format";

type Column = components["schemas"]["ColumnCounts"];

const OPEN_KEY = "odt.counts-open";
/** The most values listed for one column; the rest are only counted. */
const SHOWN = 8;
/** A large run takes a while to count: not more often than this. */
const REFRESH_MS = 3_000;

function Values({ column }: { column: Column }) {
  const { values, answered, distinct_values: distinct } = column;
  if (answered === 0) return <p className="text-muted">No answers yet.</p>;
  if (distinct > SHOWN && values[0]?.count === 1) {
    return (
      <p className="text-muted">{formatCount(distinct)} different answers, none of them repeated.</p>
    );
  }
  return (
    <>
      <ul aria-label={`Values of ${column.name}`} className="grid gap-0.5">
        {values.slice(0, SHOWN).map(({ value, count }) => (
          <li key={value} className="grid grid-cols-[minmax(0,12rem)_minmax(3rem,1fr)_auto] items-center gap-2">
            <span className="truncate" title={value}>
              {value === "" ? <span className="text-muted">(empty)</span> : value}
            </span>
            <span aria-hidden className="h-2 overflow-hidden rounded-sm bg-line">
              <span
                className="block h-full bg-accent"
                style={{ width: `${Math.min(100, (count / answered) * 100)}%` }}
              />
            </span>
            <span className="min-w-20 text-right tabular-nums">
              {formatCount(count)} <span className="text-muted">{percent(count, answered)}%</span>
            </span>
          </li>
        ))}
      </ul>
      {distinct > SHOWN && (
        <p className="text-muted">and {formatCount(distinct - SHOWN)} more values</p>
      )}
    </>
  );
}

/** A picture's value is its file's name: they are counted, never listed. */
function Pictures({ column, to }: { column: Column; to: string | null }) {
  return (
    <p className="text-muted">
      {column.answered === 0 ? "No pictures yet." : `${formatCount(column.answered)} pictures.`}{" "}
      {column.answered > 0 && to && (
        <Link to={to} className="underline">
          See them in the gallery
        </Link>
      )}
    </p>
  );
}

/** The cells that have no value to count, in words. */
function without(column: Column): string {
  const parts: [number, string][] = [
    [column.pending, "waiting"],
    [column.blocked, "blocked"],
    [column.failed, "failed"],
    [column.rejected, "rejected"],
    [column.cancelled, "cancelled"],
  ];
  return parts
    .filter(([count]) => count > 0)
    .map(([count, word]) => `${formatCount(count)} ${word}`)
    .join(" · ");
}

function Counts() {
  const { runId, live } = useRunView();
  // Which columns make pictures: what the run froze.
  const frozen = useQuery(runColumnsQuery(runId));
  const pictured = new Set(
    frozen.data?.outputs.filter((c) => isImageSpec(c.spec)).map((c) => c.id),
  );
  const project = live.summary?.project_id;
  const gallery = project ? `/projects/${project}/gallery?run=${runId}` : null;
  // Every change to a cell of the run, a review included, moves `last_seq`.
  const seq = useThrottled(live.summary?.last_seq, REFRESH_MS);
  const counts = useQuery({
    queryKey: ["analytics", "counts", runId, seq],
    // Not before it is known which columns hold file names.
    enabled: seq !== undefined && frozen.data !== undefined,
    queryFn: () =>
      unwrap(api.GET("/api/runs/{run_id}/counts", { params: { path: { run_id: runId } } })),
    placeholderData: keepPreviousData,
    gcTime: 10_000,
  });
  return (
    <QueryState query={counts}>
      {({ columns }) => (
        <ul className="grid items-start gap-x-8 gap-y-3 md:grid-cols-2 xl:grid-cols-3">
          {columns.map((column) => (
            <li key={column.column_id} aria-label={column.name} className="grid min-w-0 gap-1">
              <h3 className="flex items-baseline gap-2 font-semibold">
                <span className="truncate">{column.name}</span>
                <span className="font-normal whitespace-nowrap text-muted tabular-nums">
                  {formatCount(column.answered)} answered
                </span>
              </h3>
              {pictured.has(column.column_id) ? (
                <Pictures column={column} to={gallery} />
              ) : (
                <Values column={column} />
              )}
              <p className="text-muted tabular-nums">{without(column)}</p>
            </li>
          ))}
        </ul>
      )}
    </QueryState>
  );
}

function stored(): boolean {
  try {
    return window.localStorage.getItem(OPEN_KEY) === "1";
  } catch {
    return false;
  }
}

export function CountsPanel() {
  const { live } = useRunView();
  const [open, setOpen] = useState(stored);
  const id = useId();
  const toggle = () => {
    const next = !open;
    setOpen(next);
    try {
      window.localStorage.setItem(OPEN_KEY, next ? "1" : "0");
    } catch {
      // A browser that keeps nothing still shows them.
    }
  };
  useCommands(
    live.summary
      ? [
          {
            id: "counts",
            group: `Run ${live.summary.number}`,
            label: open ? "Hide counts per answer" : "Show counts per answer",
            run: toggle,
          },
        ]
      : [],
  );
  return (
    <section aria-label="Counts" className="col-span-2 border-t border-line text-[11px]">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={toggle}
        className="flex w-full items-center gap-1.5 px-3 py-1 text-left text-muted hover:text-ink"
      >
        <span aria-hidden>{open ? "▾" : "▸"}</span> Counts per answer
      </button>
      <div id={id} hidden={!open} className="max-h-[32vh] overflow-auto px-3 pb-2">
        {open && (
          <>
            <InlineError error={live.summaryError} />
            <Counts />
          </>
        )}
      </div>
    </section>
  );
}
