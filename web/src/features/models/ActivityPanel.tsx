import { Pill } from "@/components/pill";
import { ProgressBar } from "@/components/progress-bar";
import { QueryState } from "@/components/states";
import type { Tone } from "@/components/tone";
import { useActivity, type Activity } from "./data";
import { formatMemory } from "./format";

const STATES: Record<string, [string, Tone]> = {
  idle: ["○ idle", "muted"],
  loading_model: ["● loading a model", "working"],
  loading_lora: ["● loading a LoRA", "working"],
  generating: ["● generating", "working"],
};

interface MeterProps {
  label: string;
  value: number | null | undefined;
  max: number | null | undefined;
  text: string;
}

/** One load figure; left out when the server cannot measure it. */
function Meter({ label, value, max, text }: MeterProps) {
  if (value === null || value === undefined) return null;
  return (
    <div className="grid content-start gap-1">
      <span className="flex justify-between gap-2">
        <span className="text-muted">{label}</span>
        <span className="tabular-nums">{text}</span>
      </span>
      {!!max && <ProgressBar total={max} segments={[{ value, tone: "ok" }]} label={label} />}
    </div>
  );
}

function memory(used: number | null | undefined, total: number | null | undefined) {
  return total ? `${formatMemory(used)} of ${formatMemory(total)}` : formatMemory(used);
}

function Load({ activity }: { activity: Activity }) {
  const gpu = activity.gpu;
  return (
    <div className="grid gap-x-6 gap-y-2 sm:grid-cols-2 lg:grid-cols-3">
      <Meter
        label="CPU"
        value={activity.cpu_percent}
        max={100}
        text={`${Math.round(activity.cpu_percent ?? 0)} %`}
      />
      <Meter
        label="RAM"
        value={activity.ram_used_mb}
        max={activity.ram_total_mb}
        text={memory(activity.ram_used_mb, activity.ram_total_mb)}
      />
      <Meter
        label="GPU"
        value={gpu?.utilization_percent}
        max={100}
        text={`${Math.round(gpu?.utilization_percent ?? 0)} %`}
      />
      <Meter
        label="GPU memory"
        value={gpu?.vram_used_mb}
        max={gpu?.vram_total_mb}
        text={memory(gpu?.vram_used_mb, gpu?.vram_total_mb)}
      />
      <Meter
        label="GPU temperature"
        value={gpu?.temperature_c}
        max={null}
        text={`${Math.round(gpu?.temperature_c ?? 0)} °C`}
      />
    </div>
  );
}

/** What the image server is doing now and how loaded its machine is. */
export function ActivityPanel({ hostId }: { hostId: string }) {
  const query = useActivity(hostId);
  return (
    <section
      aria-label="Activity and load"
      className="grid content-start gap-2 rounded-lg border border-line bg-panel p-3"
    >
      <h2 className="font-sans font-semibold">Activity and load</h2>
      <QueryState query={query}>
        {(activity) => {
          if (activity.error) return <p className="text-failed">✕ {activity.error}</p>;
          const state = activity.state ?? "unknown";
          const [word, tone] = STATES[state] ?? [state, "muted"];
          return (
            <>
              <p className="flex flex-wrap items-center gap-2">
                <Pill tone={tone}>{word}</Pill>
                {activity.detail && <span>{activity.detail}</span>}
                <span className="text-muted">
                  {activity.loaded_model
                    ? `In memory: ${activity.loaded_model}`
                    : "No model in memory"}
                </span>
              </p>
              <Load activity={activity} />
              {activity.log.length > 0 && (
                <details>
                  <summary className="cursor-pointer text-muted">
                    Recent log ({activity.log.length})
                  </summary>
                  <ol className="mt-1 max-h-48 overflow-auto break-words">
                    {activity.log.map((line, index) => (
                      <li key={index}>{line}</li>
                    ))}
                  </ol>
                </details>
              )}
            </>
          );
        }}
      </QueryState>
    </section>
  );
}
