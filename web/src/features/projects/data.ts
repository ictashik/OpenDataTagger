/** What the project screens ask the server, and the keys they cache it under. */
import { useQuery } from "@tanstack/react-query";
import { api, unwrap, type components } from "@/api/client";
import { useShellProject } from "@/components/shell-slots";

export type Project = components["schemas"]["ProjectOut"];
export type StatusRun = components["schemas"]["StatusRun"];
export type Usage = components["schemas"]["ProjectUsage"];
export type RunItem = components["schemas"]["RunListItem"];
export type Host = components["schemas"]["HostOut"];

export const keys = {
  projects: ["projects"] as const,
  project: (id: string) => ["projects", id] as const,
  rows: (id: string, offset: number) => ["projects", id, "rows", offset] as const,
  columns: (id: string) => ["projects", id, "columns"] as const,
  runs: (id: string) => ["projects", id, "runs"] as const,
  status: ["status"] as const,
  usage: ["usage", "projects"] as const,
  hosts: ["hosts"] as const,
};

export const projectQuery = (id: string) => ({
  queryKey: keys.project(id),
  queryFn: () =>
    unwrap(api.GET("/api/projects/{project_id}", { params: { path: { project_id: id } } })),
});

/** The project of a screen: its data, and its name in the rail and top bar. */
export function useProjectScreen(id: string) {
  const query = useQuery(projectQuery(id));
  useShellProject({ id, name: query.data?.name });
  return query;
}

/** The server takes the file as a multipart field called `file`. */
export function uploadDataset(projectId: string, file: File) {
  return unwrap(
    api.POST("/api/projects/{project_id}/dataset", {
      params: { path: { project_id: projectId } },
      body: { file: file.name },
      bodySerializer: () => {
        const form = new FormData();
        form.append("file", file);
        return form;
      },
    }),
  );
}

/** A v1 config file: its output columns are added after the project's own. */
export function uploadConfig(projectId: string, file: File) {
  return unwrap(
    api.POST("/api/projects/{project_id}/config", {
      params: { path: { project_id: projectId } },
      body: { file: file.name },
      bodySerializer: () => {
        const form = new FormData();
        form.append("file", file);
        return form;
      },
    }),
  );
}

export function isActive(status: string): boolean {
  return status === "running" || status === "waiting" || status === "draft";
}
