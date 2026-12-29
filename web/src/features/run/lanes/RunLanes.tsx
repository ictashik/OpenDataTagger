/**
 * Who is doing what: a lane per machine working on this run, under the grid,
 * from the same live summary as the header, so the two never disagree about the
 * run. Every machine, working or not, is in Fleet.
 */
import { Link } from "react-router";
import type { components } from "@/api/client";
import { QueryState } from "@/components/states";
import { statusInfo } from "@/components/status";
import { TONE_TEXT } from "@/components/tone";
import { cn } from "@/lib/cn";
import { useRunView } from "../context";

type Machine = components["schemas"]["MachineSummary"];
type RunStatus = components["schemas"]["RunSummary"]["status"];

/** More slot blocks than this would not fit; the count says the rest. */
const MAX_BLOCKS = 12;

/**
 * Between two cells a machine reads as idle, and machines shared by several
 * runs are often on another run's cell. One that answered for this run in the
 * last minute is still working on it, so lanes do not come and go each second.
 */
function between(machine: Machine, status: RunStatus): boolean {
  return status === "running" && machine.state === "idle" && machine.rate_per_min > 0;
}

/** A machine being drained keeps its lane until its last cell is in. */
function onThisRun(machine: Machine, status: RunStatus): boolean {
  return machine.in_flight > 0 || machine.state === "working" || between(machine, status);
}

function Lane({ machine, status }: { machine: Machine; status: RunStatus }) {
  const state = between(machine, status) ? "working" : machine.state;
  const { label, tone } = statusInfo("machine", state);
  const slots = Math.max(machine.slots, machine.in_flight);
  return (
    <li className="grid grid-cols-[minmax(5rem,9rem)_auto_4.5rem_minmax(0,1fr)] items-center gap-2">
      <span className="truncate font-semibold" title={machine.name}>
        {machine.name}
      </span>
      <span
        role="img"
        aria-label={`${machine.in_flight} of ${machine.slots} slots busy`}
        className="flex min-w-16 gap-0.5"
      >
        {Array.from({ length: Math.min(slots, MAX_BLOCKS) }, (_, i) => (
          <i
            key={i}
            className={cn(
              "h-2.5 w-3.5 rounded-sm border",
              i < machine.in_flight ? "border-working bg-working" : "border-line bg-line",
              state !== "working" && state !== "idle" && "bg-transparent",
            )}
          />
        ))}
      </span>
      <span className="text-right tabular-nums">
        {machine.rate_per_min > 0 ? `${Math.round(machine.rate_per_min)} /min` : "—"}
      </span>
      <span className={cn("truncate", TONE_TEXT[tone])}>{label}</span>
    </li>
  );
}

export function RunLanes() {
  const { live } = useRunView();
  const { summary, summaryError, refetchSummary } = live;
  return (
    <div className="h-full overflow-auto px-3 py-2 text-[11px]">
      <QueryState
        query={{
          data: summary,
          error: summaryError,
          isError: summaryError !== null,
          refetch: refetchSummary,
        }}
      >
        {({ machines, status }) => {
          if (machines.length === 0) {
            return (
              <p className="text-muted">
                No machine is known.{" "}
                <Link to="/fleet" className="underline">
                  Add a host in Fleet
                </Link>
                .
              </p>
            );
          }
          const busy = machines.filter((machine) => onThisRun(machine, status));
          if (busy.length === 0) {
            return (
              <p className="text-muted">
                No machine is working on this run.{" "}
                <Link to="/fleet" className="underline">
                  See them all in Fleet
                </Link>
                .
              </p>
            );
          }
          return (
            <ul aria-label="Machine lanes" className="grid gap-x-6 gap-y-0.5 xl:grid-cols-2">
              {busy.map((machine) => (
                <Lane key={machine.id} machine={machine} status={status} />
              ))}
            </ul>
          );
        }}
      </QueryState>
    </div>
  );
}
