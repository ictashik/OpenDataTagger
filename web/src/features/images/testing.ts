/** Invented image cells for the tests of the gallery and the run screens. */
import type { GalleryCell, GalleryImage } from "./data";

export const fileOf = (id: string) => `files/p1/images/${id}.png`;

export function image(id: string, over: Partial<GalleryImage> = {}): GalleryImage {
  return {
    id,
    url: `/api/images/${id}/file`,
    file: fileOf(id),
    seed: 41,
    current: true,
    verdict: null,
    verdict_reason: null,
    machine: "pictures",
    model: "fake/pictures",
    elapsed_ms: 2000,
    params: {
      model_id: "fake/pictures",
      prompt: `A drawing for ${id}`,
      width: 512,
      height: 768,
      steps: 30,
      guidance_scale: 7.5,
      scheduler: "default",
      negative_prompt: "blurry",
      loras: [{ id: "fake/style-lora", scale: 0.8 }],
      seed: 41,
    },
    created_at: "2026-01-02T00:00:00+00:00",
    ...over,
  };
}

/** Cell `id` is row `id` of the data, with one picture `img<id>` unless said otherwise. */
export function imageCell(id: number, over: Partial<GalleryCell> = {}): GalleryCell {
  const images = over.images ?? [image(`img${id}`)];
  return {
    cell_id: id,
    project_id: "p1",
    project_name: "Field notes",
    run_id: "r1",
    run_number: 1,
    row_idx: id - 1,
    column_id: "col-0",
    column: "portrait",
    status: "done",
    error: null,
    flag: null,
    review: null,
    label: null,
    shown: images[0]?.id ?? null,
    ...over,
    images,
  };
}
