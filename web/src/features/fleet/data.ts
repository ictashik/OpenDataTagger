import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, unwrap, type components } from "@/api/client";

export type Host = components["schemas"]["HostOut"];
export type Machine = components["schemas"]["MachineOut"];
export type Kind = components["schemas"]["HostIn"]["kind"];
export type HostPatch = components["schemas"]["HostPatch"];

/** The same key the start-run dialog uses, so a change here shows there. */
export const HOSTS = ["hosts"] as const;

export function useHosts() {
  return useQuery({
    queryKey: HOSTS,
    queryFn: () => unwrap(api.GET("/api/hosts")),
    // The engine probes hosts on a timer: keep their health fresh.
    refetchInterval: 4_000,
  });
}

/** Cells answered and tokens used, per machine that has done anything. */
export function useUsage() {
  return useQuery({
    queryKey: ["fleet", "usage"],
    queryFn: () => unwrap(api.GET("/api/machines/usage")),
    // Counted over every run there is: not on every probe.
    refetchInterval: 15_000,
  });
}

/** A change to the fleet: reload it afterwards, however it went. */
export function useFleetMutation<Variables, Result>(
  mutationFn: (variables: Variables) => Promise<Result>,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn,
    onSettled: () => queryClient.invalidateQueries({ queryKey: HOSTS }),
  });
}

export const probeHost = (id: string) =>
  unwrap(api.POST("/api/hosts/{host_id}/probe", { params: { path: { host_id: id } } }));

export const patchHost = (id: string, body: HostPatch) =>
  unwrap(api.PATCH("/api/hosts/{host_id}", { params: { path: { host_id: id } }, body }));

export const patchMachine = (id: string, body: { trusted?: boolean; drained?: boolean }) =>
  unwrap(api.PATCH("/api/machines/{machine_id}", { params: { path: { machine_id: id } }, body }));

/** The version most machines run; null when they all agree or none says. */
export function commonVersion(machines: Machine[]): string | null {
  const counts = new Map<string, number>();
  for (const { version } of machines) {
    if (version) counts.set(version, (counts.get(version) ?? 0) + 1);
  }
  if (counts.size < 2) return null;
  // On a tie, the newer one is the one the others differ from.
  return [...counts.keys()].sort(
    (a, b) => counts.get(b)! - counts.get(a)! || b.localeCompare(a, undefined, { numeric: true }),
  )[0];
}
