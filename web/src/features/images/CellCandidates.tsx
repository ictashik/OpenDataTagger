/**
 * The pictures one cell has, under its answer in the run inspector and the
 * review queue: choosing another one is an `edit` review holding its file (§22).
 */
import { useQuery } from "@tanstack/react-query";
import { InlineError } from "@/components/states";
import type { CellView } from "@/features/run/grid/cellStore";
import { cn } from "@/lib/cn";
import { cellImagesQuery } from "./data";
import { Picture } from "./Picture";

export function CellCandidates({
  cell,
  pending,
  onChoose,
}: {
  cell: CellView;
  pending: boolean;
  /** Called with the picture's file, which is the value of the edit. */
  onChoose: (file: string) => void;
}) {
  const query = useQuery(cellImagesQuery(cell.id, cell.seq));
  const item = query.data;
  if (query.isError) return <InlineError error={query.error} />;
  if (!item) return null;
  // Nothing to choose between while the cell shows its only picture.
  if (item.images.length < 2 && item.shown !== null) return null;
  const settled = ["done", "skipped", "failed"].includes(cell.status);
  return (
    <div role="group" aria-label="Pictures of this cell" className="grid gap-1">
      <p className="text-[11px] text-muted">
        {item.shown === null
          ? "No picture is in use. Choose one:"
          : "Choose which picture the cell holds:"}
      </p>
      <ul className="flex flex-wrap gap-1.5">
        {item.images.map((image, index) => {
          const inUse = image.id === item.shown;
          const label = `Picture ${index + 1}${image.current ? "" : ", made before a re-run"}`;
          return (
            <li key={image.id} className="grid justify-items-center gap-0.5">
              <button
                type="button"
                aria-pressed={inUse}
                aria-label={inUse ? `${label}, in use` : `Use ${label.toLowerCase()}`}
                disabled={!settled || pending}
                onClick={() => !inUse && onChoose(image.file)}
                className={cn(
                  "rounded-md border-2 p-0.5",
                  inUse ? "border-accent" : "border-line hover:border-muted",
                )}
              >
                <Picture src={image.url} alt="" className="size-16 rounded object-contain" />
              </button>
              <span className="text-[10px] text-muted">
                {inUse ? "in use" : image.current ? `${index + 1}` : "earlier"}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
