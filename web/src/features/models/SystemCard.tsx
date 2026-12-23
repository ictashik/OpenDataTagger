import { ProgressBar } from "@/components/progress-bar";
import type { System } from "./data";
import { formatBytes, formatMemory } from "./format";

/** What the machine behind the host can hold (v1's capability and disk report). */
export function SystemCard({ system }: { system: System }) {
  const local = system.source === "this computer";
  const { disk_free_bytes: free, disk_total_bytes: total } = system;
  const memory = [
    system.vram_total_mb &&
      `GPU ${formatMemory(system.vram_total_mb)}` +
        (system.vram_free_mb ? ` (${formatMemory(system.vram_free_mb)} free)` : ""),
    system.ram_mb && `RAM ${formatMemory(system.ram_mb)}`,
  ].filter(Boolean);
  const libraries = [
    system.torch && `torch ${system.torch}`,
    system.diffusers && `diffusers ${system.diffusers}`,
  ].filter(Boolean);
  return (
    <section
      aria-label="Machine"
      className="grid content-start gap-2 rounded-lg border border-line bg-panel p-3"
    >
      <h2 className="font-sans font-semibold">
        {local ? "This computer" : "The image server's machine"}
      </h2>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1">
        <dt className="text-muted">Processor</dt>
        <dd>{[system.device, system.backend].filter(Boolean).join(" · ") || "—"}</dd>
        <dt className="text-muted">Memory</dt>
        <dd>{memory.join(" · ") || "—"}</dd>
        {free !== null && total !== null && (
          <>
            <dt className="text-muted">Disk for models</dt>
            <dd className="grid gap-1">
              <span>
                {formatBytes(free)} free of {formatBytes(total)}
              </span>
              <ProgressBar
                total={total}
                segments={[{ value: total - free, tone: "muted" }]}
                label="Disk used"
              />
            </dd>
          </>
        )}
        {libraries.length > 0 && (
          <>
            <dt className="text-muted">Libraries</dt>
            <dd>{libraries.join(" · ")}</dd>
          </>
        )}
      </dl>
      {local && (
        <p className="font-sans text-muted">
          Where ODT runs. If this Ollama is reached through a tunnel, these are not its numbers.
        </p>
      )}
      {system.warning && <p className="text-attention">! {system.warning}</p>}
    </section>
  );
}
