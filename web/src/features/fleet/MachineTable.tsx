import { useState } from "react";
import { InlineError } from "@/components/states";
import { DataTable } from "@/components/table";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { useSchedule } from "@/features/schedule/data";
import { MachineHours } from "@/features/schedule/MachineHours";
import { formatCount } from "@/lib/format";
import {
  commonVersion,
  patchMachine,
  useFleetMutation,
  useUsage,
  type Host,
  type Machine,
} from "./data";

interface Row {
  host: Host;
  machine: Machine;
  label: string;
}

function Health({ host, machine }: Row) {
  if (!host.enabled) return <span className="text-muted">○ host disabled</span>;
  if (!machine.healthy) return <span className="text-failed">✕ down</span>;
  return <span className="text-accent">✓ up</span>;
}

export function MachineTable({ hosts }: { hosts: Host[] }) {
  const rows: Row[] = hosts.flatMap((host) =>
    host.machines.map((machine) => ({ host, machine, label: `${host.name}/${machine.name}` })),
  );
  const usual = commonVersion(rows.map((row) => row.machine));
  const usage = useUsage();
  const schedule = useSchedule();
  const hours = new Map(schedule.data?.machines.map((found) => [found.machine_id, found]));
  const used = new Map(usage.data?.map((found) => [found.machine_id, found]));
  /** A dash until counted: nothing done and not yet known are not the same. */
  const counted = (id: string, key: "cells" | "prompt_tokens" | "completion_tokens") =>
    usage.data ? formatCount(used.get(id)?.[key] ?? 0) : "—";
  const [trusting, setTrusting] = useState<Row | null>(null);
  const change = useFleetMutation(
    ({ id, ...body }: { id: string; trusted?: boolean; drained?: boolean }) =>
      patchMachine(id, body),
  );

  return (
    <>
      <InlineError error={change.error} />
      <InlineError error={usage.error} />
      <InlineError error={schedule.error} />
      {usual && (
        <p className="text-attention">
          Machines run different versions; most run {usual}. Answers can differ between versions.
        </p>
      )}
      <DataTable
        label="Machines"
        rows={rows}
        rowKey={(row) => row.machine.id}
        columns={[
          {
            id: "machine",
            header: "Machine",
            cell: (row) => <span className="font-semibold">{row.label}</span>,
          },
          {
            id: "models",
            header: "Models",
            cell: ({ machine }) => (
              <div className="max-w-[36ch] break-words">{machine.models.join(", ") || "none"}</div>
            ),
          },
          { id: "slots", header: "Slots", numeric: true, cell: ({ machine }) => machine.slots },
          {
            id: "context",
            header: "Context",
            numeric: true,
            cell: ({ machine }) =>
              machine.context_length === null ? "—" : formatCount(machine.context_length),
          },
          {
            id: "version",
            header: "Version",
            cell: ({ machine }) =>
              usual && machine.version && machine.version !== usual ? (
                <span className="text-attention">! {machine.version} (differs)</span>
              ) : (
                (machine.version ?? "—")
              ),
          },
          {
            id: "cells",
            header: "Cells done",
            numeric: true,
            cell: ({ machine }) => counted(machine.id, "cells"),
          },
          {
            id: "tokens",
            header: "Tokens in / out",
            numeric: true,
            cell: ({ machine }) => (
              <span className="whitespace-nowrap">
                {counted(machine.id, "prompt_tokens")} / {counted(machine.id, "completion_tokens")}
              </span>
            ),
          },
          { id: "health", header: "Health", cell: (row) => <Health {...row} /> },
          {
            id: "trust",
            header: "Trust",
            cell: (row) => (
              <span className="flex items-center gap-2 whitespace-nowrap">
                <span className={row.machine.trusted ? "text-accent" : "text-attention"}>
                  {row.machine.trusted ? "trusted" : "not trusted"}
                </span>
                <Button
                  size="sm"
                  disabled={change.isPending}
                  aria-label={`${row.machine.trusted ? "Stop trusting" : "Trust"} ${row.label}`}
                  onClick={() =>
                    row.machine.trusted
                      ? change.mutate({ id: row.machine.id, trusted: false })
                      : setTrusting(row)
                  }
                >
                  {row.machine.trusted ? "Stop trusting" : "Trust…"}
                </Button>
              </span>
            ),
          },
          {
            id: "work",
            header: "New work",
            cell: (row) => (
              <span className="flex items-center gap-2 whitespace-nowrap">
                <span className={row.machine.drained ? "text-muted" : undefined}>
                  {row.machine.drained ? "drained" : "takes work"}
                </span>
                <Button
                  size="sm"
                  disabled={change.isPending}
                  aria-label={`${row.machine.drained ? "Resume" : "Drain"} ${row.label}`}
                  onClick={() =>
                    change.mutate({ id: row.machine.id, drained: !row.machine.drained })
                  }
                >
                  {row.machine.drained ? "Resume" : "Drain"}
                </Button>
              </span>
            ),
          },
          {
            id: "hours",
            header: "Hours",
            cell: ({ machine, label }) => (
              <MachineHours label={label} found={hours.get(machine.id)} now={schedule.data?.now} />
            ),
          },
        ]}
      />
      <Dialog open={trusting !== null} onOpenChange={(open) => !open && setTrusting(null)}>
        <DialogContent
          title={`Trust ${trusting?.label}?`}
          description="It will be sent the rows of your data: every project that does not list its own machines can use it. Trust it only if you control it, or are content for its owner to read the data."
        >
          <p className="break-all text-muted">{trusting?.host.base_url}</p>
          <div className="flex justify-end gap-2">
            <Button onClick={() => setTrusting(null)}>Cancel</Button>
            <Button
              variant="primary"
              onClick={() => {
                if (trusting) change.mutate({ id: trusting.machine.id, trusted: true });
                setTrusting(null);
              }}
            >
              Trust it
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
