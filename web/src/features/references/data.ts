/** A project's reference files (§23, §26): what the screens ask about them. */
import { api, unwrap, type components } from "@/api/client";
import { assessMachines } from "@/features/projects/machines";
import type { Host } from "@/features/projects/data";

export type Reference = components["schemas"]["ReferenceOut"];
export type References = components["schemas"]["ReferencesOut"];

export const referencesKey = (projectId: string) => ["projects", projectId, "references"] as const;

/** While a file is being indexed the list is asked for again (a GET starts nothing). */
export const referencesQuery = (projectId: string) => ({
  queryKey: referencesKey(projectId),
  queryFn: () =>
    unwrap(
      api.GET("/api/projects/{project_id}/references", {
        params: { path: { project_id: projectId } },
      }),
    ),
  refetchInterval: (query: { state: { data: References | undefined } }) =>
    query.state.data?.files.some((file) => file.status === "pending") ? 1500 : (false as const),
});

export function uploadReference(projectId: string, file: File, embeddingModel: string) {
  return unwrap(
    api.POST("/api/projects/{project_id}/references", {
      params: { path: { project_id: projectId } },
      body: { file: file.name, embedding_model: embeddingModel },
      bodySerializer: () => {
        const form = new FormData();
        form.append("file", file);
        form.append("embedding_model", embeddingModel);
        return form;
      },
    }),
  );
}

/**
 * The tags the allowed `ollama` machines have, the ones named like embedding
 * models first: only those machines make vectors.
 */
export function vectorModels(hosts: Host[], allowedMachines: string[] | null): string[] {
  const ollama = hosts.filter((host) => host.kind === "ollama");
  const tags = assessMachines(ollama, [], allowedMachines).flatMap((machine) => machine.models);
  const rank = (tag: string) => (/embed/i.test(tag) ? 0 : 1);
  return [...new Set(tags)].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
}

export function sizeInWords(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
