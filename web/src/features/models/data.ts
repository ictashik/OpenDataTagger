import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api, unwrap, type components } from "@/api/client";
import { HOSTS } from "@/features/fleet/data";

export type HostModels = components["schemas"]["HostModelsOut"];
export type HostModel = components["schemas"]["HostModelOut"];
export type PullJob = components["schemas"]["PullJobOut"];
export type System = components["schemas"]["SystemOut"];
export type Activity = components["schemas"]["ActivityOut"];
export type DownloadKind = components["schemas"]["PullIn"]["kind"];

const modelsKey = (hostId: string) => ["models", hostId] as const;
const jobKey = (hostId: string, id: string) => ["model-job", hostId, id] as const;

export const isActive = (job: PullJob) => job.state === "queued" || job.state === "downloading";

/** What one host has, asked of it now. */
export function useHostModels(hostId: string) {
  return useQuery({
    queryKey: modelsKey(hostId),
    queryFn: () =>
      unwrap(api.GET("/api/hosts/{host_id}/models", { params: { path: { host_id: hostId } } })),
  });
}

const fetchJob = (hostId: string, id: string) =>
  unwrap(
    api.GET("/api/hosts/{host_id}/models/pull/{job}", {
      params: { path: { host_id: hostId, job: id } },
    }),
  );

/** The latest of a download `useJob` is following; asks nothing itself. */
export function useJobSeen(hostId: string, listed: PullJob): PullJob {
  return useQuery({
    queryKey: jobKey(hostId, listed.id),
    queryFn: () => fetchJob(hostId, listed.id),
    initialData: listed,
    enabled: false,
  }).data;
}

/**
 * One download, followed until it ends. When it does, the host is asked again
 * for what it has.
 */
export function useJob(hostId: string, listed: PullJob) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: jobKey(hostId, listed.id),
    queryFn: () => fetchJob(hostId, listed.id),
    initialData: listed,
    refetchInterval: (q) => (q.state.data && isActive(q.state.data) ? 1_000 : false),
  });
  const job = query.data;
  const active = isActive(job);
  const wasActive = useRef(active);
  useEffect(() => {
    if (wasActive.current && !active) {
      void queryClient.invalidateQueries({ queryKey: modelsKey(hostId) });
      void queryClient.invalidateQueries({ queryKey: HOSTS });
    }
    wasActive.current = active;
  }, [active, hostId, queryClient]);
  return { job, error: query.error };
}

/**
 * Starts a download. A token is read through `secret` once, when the request is
 * made: TanStack keeps a mutation's variables, and must not keep the token.
 */
export function usePull(hostId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      name,
      kind,
      secret,
    }: {
      name: string;
      kind: DownloadKind;
      secret?: () => string;
    }) => {
      const token = secret?.();
      return unwrap(
        api.POST("/api/hosts/{host_id}/models/pull", {
          params: { path: { host_id: hostId } },
          body: { name, kind, ...(token ? { token } : {}) },
        }),
      );
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: modelsKey(hostId) }),
  });
}

export function useDelete(hostId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (name: string) =>
      api.DELETE("/api/hosts/{host_id}/models", {
        params: { path: { host_id: hostId }, query: { name } },
      }),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: modelsKey(hostId) }),
        queryClient.invalidateQueries({ queryKey: HOSTS }),
      ]),
  });
}

/** What an image server is doing; asked every two seconds while on screen. */
export function useActivity(hostId: string) {
  return useQuery({
    queryKey: ["activity", hostId],
    queryFn: () =>
      unwrap(api.GET("/api/hosts/{host_id}/activity", { params: { path: { host_id: hostId } } })),
    refetchInterval: 2_000,
  });
}
