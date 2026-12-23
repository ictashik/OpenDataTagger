/** Which columns make images, and where the picture a value names is (DESIGN §22). */
import type { components } from "@/api/client";

type Spec = Pick<components["schemas"]["ColumnSpec"], "extra">;

/** As the server decides it: `extra.image`, or the `ImageParams` v1 stored. */
export function isImageSpec(spec: Spec | undefined): boolean {
  if (!spec) return false;
  const { image, ImageParams } = spec.extra;
  return (image !== undefined && image !== null) || String(ImageParams ?? "").trim() !== "";
}

// files/<project_id>/images/<image_id>.<png|jpg>: the name is the image's id.
const FILE = /^files\/[A-Za-z0-9_-]+\/images\/([A-Za-z0-9_-]+)\.(png|jpg)$/;

/** The address of the picture an image cell's value names; null for any other value. */
export function imageUrl(value: string | null | undefined): string | null {
  const id = value ? FILE.exec(value)?.[1] : undefined;
  return id ? `/api/images/${id}/file` : null;
}
