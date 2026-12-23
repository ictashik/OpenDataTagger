/**
 * Who is doing what: a lane per machine under the grid. It polls the run's
 * summary rather than opening one more event stream: a browser allows only a
 * few per server, and the grid holds one.
 */
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api, unwrap, type components } from "@/api/client";
import { QueryState } from "@/components/states";
import { statusInfo } from "@/components/status";
import { TONE_TEXT } from "@/components/tone";
import { cn } from "@/lib/cn";
import { useRunView } from "../context";

type Machine = components["schemas"]["MachineSummary"];

/** More slot blocks than this would not fit; the count says the rest. */
const MAX_BLOCKS = 12;

function Lane({ machine }: { machine: Machine }) {
  const { label, tone } = statusInfo("machine", machine.state);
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
              machine.state !== "working" && machine.state !== "idle" && "bg-transparent",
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
  const { runId } = useRunView();
  const run = useQuery({
    queryKey: ["runs", runId, "lanes"],
    queryFn: () => unwrap(api.GET("/api/runs/{run_id}", { params: { path: { run_id: runId } } })),
    refetchInterval: (query) =>
      ["running", "draft"].includes(query.state.data?.status ?? "") ? 1_500 : 5_000,
  });
  return (
    <div className="max-h-[28vh] overflow-auto px-3 py-2 text-[11px]">
      <QueryState query={run}>
        {({ machines }) =>
          machines.length === 0 ? (
            <p className="text-muted">
              No machine is known.{" "}
              <Link to="/fleet" className="underline">
                Add a host in Fleet
              </Link>
              .
            </p>
          ) : (
            <ul aria-label="Machine lanes" className="grid gap-x-6 gap-y-0.5 xl:grid-cols-2">
              {machines.map((machine) => (
                <Lane key={machine.id} machine={machine} />
              ))}
            </ul>
          )
        }
      </QueryState>
    </div>
  );
}
