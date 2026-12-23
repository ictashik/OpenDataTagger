/** What the night shift asks the server (DESIGN §24, §26). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, unwrap } from "@/api/client";
import type { HoursWindow } from "./hours";

export const SCHEDULE = ["schedule"] as const;

/** Every machine's hours, and whether they close it now. */
export function useSchedule() {
  return useQuery({
    queryKey: SCHEDULE,
    queryFn: () => unwrap(api.GET("/api/schedule")),
    // Windows open and close by the clock.
    refetchInterval: 30_000,
  });
}

/** null: any time. */
export function useSetHours(machine_id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (hours: HoursWindow[] | null) =>
      unwrap(
        api.PATCH("/api/machines/{machine_id}", {
          params: { path: { machine_id } },
          body: { hours },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: SCHEDULE }),
  });
}
