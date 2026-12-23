/**
 * Which machines a run started now would use, and why each other one would not.
 * The server has no preview route, so this repeats `assess_machine` of
 * odt.engine.runs: keep the order of the reasons the same.
 */
import type { Host } from "./data";

export interface MachineChoice {
  id: string;
  label: string;
  models: string[];
  /** Why it would take no work; null when it would. */
  reason: string | null;
}

export function assessMachines(
  hosts: Host[],
  models: string[],
  allowedMachines: string[] | null,
): MachineChoice[] {
  return hosts.flatMap((host) =>
    host.machines.map((machine) => {
      let reason: string | null = null;
      if (allowedMachines !== null && !allowedMachines.includes(machine.id)) {
        reason = "not allowed by the project";
      } else if (!machine.trusted) reason = "not trusted";
      else if (!host.enabled) reason = "its host is disabled";
      else if (machine.drained) reason = "drained";
      else if (!machine.healthy) reason = "down";
      else if (models.length > 0 && !models.some((m) => machine.models.includes(m))) {
        const has = machine.models.join(", ") || "no model";
        reason = `does not have ${models.join(", ")} (has ${has})`;
      }
      return {
        id: machine.id,
        label: `${host.name}/${machine.name}`,
        models: machine.models,
        reason,
      };
    }),
  );
}

/** Every model any machine has, the one most usable machines have first. */
export function knownModels(hosts: Host[], allowedMachines: string[] | null): string[] {
  const choices = assessMachines(hosts, [], allowedMachines);
  const usable = choices.filter((c) => c.reason === null);
  const served = (tag: string) => usable.filter((c) => c.models.includes(tag)).length;
  return [...new Set(choices.flatMap((c) => c.models))].sort(
    (a, b) => served(b) - served(a) || a.localeCompare(b),
  );
}
