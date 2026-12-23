/** What the image screens ask the server. Looking starts nothing (I5). */
import { api, unwrap, type components } from "@/api/client";

export type GalleryCell = components["schemas"]["GalleryCell"];
export type GalleryImage = components["schemas"]["GalleryImage"];
export type ImageOptions = components["schemas"]["ImageOptions"];

export const imageKeys = {
  all: ["images"] as const,
  options: ["images", "options"] as const,
  cell: (cellId: number) => ["images", "cell", cellId] as const,
  run: (runId: string) => ["images", "run", runId] as const,
};

/** Asks the image servers what they have: a GET, so it changes nothing there. */
export const imageOptionsQuery = {
  queryKey: imageKeys.options,
  queryFn: () => unwrap(api.GET("/api/images/options")),
  staleTime: 30_000,
};

/** One cell's pictures; null for a cell with none that did not fail. */
export function cellImagesQuery(cellId: number, seq: number) {
  return {
    queryKey: [...imageKeys.cell(cellId), seq],
    queryFn: async (): Promise<GalleryCell | null> => {
      const found = await unwrap(
        api.GET("/api/images", { params: { query: { cell_id: cellId } } }),
      );
      return found.items[0] ?? null;
    },
    // The same cell a change ago stays up until the answer comes.
    placeholderData: (previous: GalleryCell | null | undefined) =>
      previous?.cell_id === cellId ? previous : undefined,
  };
}
