/** The gallery's questions and actions (DESIGN §22, §26). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api, unwrap, type components } from "@/api/client";
import { imageKeys } from "@/features/images/data";

export type Filter = "all" | "failed" | "unreviewed" | "approved" | "rejected";

export const FILTERS: { id: Filter; label: string; none: string }[] = [
  { id: "all", label: "All", none: "No pictures yet." },
  { id: "failed", label: "Failed", none: "No picture failed." },
  { id: "unreviewed", label: "Unreviewed", none: "Nothing is waiting for a review." },
  { id: "approved", label: "Approved", none: "Nothing is approved yet." },
  { id: "rejected", label: "Rejected", none: "Nothing is rejected." },
];

export const PAGE_SIZE = 60;

export interface Scope {
  projectId?: string;
  runId?: string;
}

const query = ({ projectId, runId }: Scope, filter: Filter, offset: number, limit: number) =>
  unwrap(
    api.GET("/api/images", {
      params: {
        query: { project_id: projectId, run_id: runId, filter, offset, limit },
      },
    }),
  );

/**
 * One page of the gallery. It is read again whenever a run it covers moves:
 * the small status request says so, and a GET starts nothing (I5).
 */
export function useGallery(scope: Scope, filter: Filter, page: number) {
  const queryClient = useQueryClient();
  const status = useQuery({
    queryKey: ["status"],
    queryFn: () => unwrap(api.GET("/api/status")),
    refetchInterval: (q) =>
      q.state.data?.runs.some((run) => run.status === "running" || run.status === "waiting")
        ? 2_000
        : 10_000,
  });
  const stamp = status.data?.runs
    .filter((run) => !scope.projectId || run.project_id === scope.projectId)
    .map((run) => {
      const { done, failed, pending, leased } = run.counts;
      return `${run.id} ${run.status} ${done} ${failed} ${pending} ${leased}`;
    })
    .join();
  const seen = useRef(stamp);
  useEffect(() => {
    if (seen.current !== undefined && seen.current !== stamp)
      void queryClient.invalidateQueries({ queryKey: [...imageKeys.all, "gallery"] });
    seen.current = stamp;
  }, [stamp, queryClient]);

  return useQuery({
    queryKey: [...imageKeys.all, "gallery", scope.projectId, scope.runId, filter, page],
    queryFn: () => query(scope, filter, page * PAGE_SIZE, PAGE_SIZE),
    // Turning a page or a filter keeps the last one up until the next is here.
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[2] === scope.projectId ? previous : undefined,
  });
}

/** Every failed image cell of the scope, however many pages of them. */
export async function failedCells(scope: Scope): Promise<number[]> {
  const ids: number[] = [];
  for (;;) {
    const found = await query(scope, "failed", ids.length, 500);
    ids.push(...found.items.map((item) => item.cell_id));
    if (found.items.length === 0 || ids.length >= found.total) return ids;
  }
}

/** The server takes at most this many cells in one request. */
const AT_ONCE = 10_000;

function save(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  // The download has its own copy by then.
  setTimeout(() => URL.revokeObjectURL(url), 1_000);
}

export interface ReviewRequest {
  cellId: number;
  action: components["schemas"]["ReviewIn"]["action"];
  value?: string;
}

export function useGalleryActions() {
  const queryClient = useQueryClient();
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: imageKeys.all }),
      queryClient.invalidateQueries({ queryKey: ["status"] }),
    ]);

  const review = useMutation({
    mutationFn: async ({ cellId, action, value }: ReviewRequest) => {
      const path = { cell_id: cellId };
      if (action === "accept") {
        // This page may be old. A choice made elsewhere since it was read
        // would be undone by an accept (§5), so look first.
        const now = await unwrap(api.GET("/api/cells/{cell_id}", { params: { path } }));
        if (now.review)
          throw new Error("This cell was reviewed elsewhere just now. Look at it again.");
      }
      return unwrap(
        api.POST("/api/cells/{cell_id}/review", { params: { path }, body: { action, value } }),
      );
    },
    onSettled: refresh,
  });

  const rerun = useMutation({
    mutationFn: async ({ cellIds, sameSeed }: { cellIds: number[]; sameSeed: boolean }) => {
      const done: components["schemas"]["CellsRerunOut"] = { rerun: [], refused: [] };
      for (let start = 0; start < cellIds.length; start += AT_ONCE) {
        const part = await unwrap(
          api.POST("/api/cells/rerun", {
            body: { cell_ids: cellIds.slice(start, start + AT_ONCE), same_seed: sameSeed },
          }),
        );
        done.rerun.push(...part.rerun);
        done.refused.push(...part.refused);
      }
      return done;
    },
    onSettled: refresh,
  });

  const zip = useMutation({
    mutationFn: async (body: components["schemas"]["ImageZipIn"]) => {
      const { data, response } = await api.POST("/api/images/zip", { body, parseAs: "blob" });
      const name = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "");
      save(data as Blob, name?.[1] ?? "images.zip");
    },
  });

  return { review, rerun, zip };
}

export type GalleryActions = ReturnType<typeof useGalleryActions>;
