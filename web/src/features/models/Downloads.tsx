import { Pill } from "@/components/pill";
import { ProgressBar } from "@/components/progress-bar";
import { InlineError } from "@/components/states";
import type { Tone } from "@/components/tone";
import { formatDuration } from "@/lib/format";
import { isActive, useJob, type PullJob } from "./data";
import { formatBytes } from "./format";

const STATES: Record<PullJob["state"], [string, Tone]> = {
  queued: ["○ queued", "muted"],
  downloading: ["● downloading", "working"],
  complete: ["✓ done", "ok"],
  error: ["✕ failed", "failed"],
};

function Download({ hostId, listed }: { hostId: string; listed: PullJob }) {
  const { job, error } = useJob(hostId, listed);
  const [word, tone] = STATES[job.state];
  const active = isActive(job);
  const figures = active
    ? [
        job.bytes_total && `${formatBytes(job.bytes_done)} of ${formatBytes(job.bytes_total)}`,
        job.bytes_per_second && `${formatBytes(job.bytes_per_second)}/s`,
        job.eta_seconds !== null && `${formatDuration(job.eta_seconds)} left`,
      ].filter(Boolean)
    : [];
  return (
    <li className="grid gap-1 border-t border-line py-2 first:border-t-0 first:pt-0 last:pb-0">
      <p className="flex flex-wrap items-center gap-2">
        <span className="font-semibold break-all">{job.name}</span>
        {job.kind === "lora" && <span className="text-muted">LoRA</span>}
        <Pill tone={tone}>{word}</Pill>
        {active && job.percent !== null && (
          <span className="tabular-nums">{Math.floor(job.percent)} %</span>
        )}
      </p>
      {active && job.percent !== null && (
        <ProgressBar
          total={100}
          segments={[{ value: job.percent, tone: "working" }]}
          label={`Downloading ${job.name}`}
        />
      )}
      <p className="text-muted break-words">{[...figures, job.message].join(" · ")}</p>
      <InlineError error={error} />
    </li>
  );
}

/** The downloads ODT has started on this host since it last started. */
export function Downloads({ hostId, jobs }: { hostId: string; jobs: PullJob[] }) {
  if (jobs.length === 0) return null;
  return (
    <section aria-label="Downloads" className="rounded-lg border border-line bg-panel p-3">
      <h2 className="mb-2 font-sans font-semibold">Downloads</h2>
      <ul>
        {jobs.map((job) => (
          <Download key={job.id} hostId={hostId} listed={job} />
        ))}
      </ul>
    </section>
  );
}
