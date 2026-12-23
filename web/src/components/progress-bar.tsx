import { cn } from "@/lib/cn";
import { percent } from "@/lib/format";
import { TONE_FILL, type Tone } from "./tone";

/**
 * A segmented bar. Segments are counts out of `total`; the announced value is
 * the share of the first one (what is done).
 */
export function ProgressBar({
  total,
  segments,
  label,
  className,
}: {
  total: number;
  segments: { value: number; tone: Tone }[];
  label: string;
  className?: string;
}) {
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent(segments[0]?.value ?? 0, total)}
      className={cn("flex h-[5px] overflow-hidden rounded-full bg-line", className)}
    >
      {segments.map(({ value, tone }, index) => (
        <span
          key={index}
          className={TONE_FILL[tone]}
          style={{ width: `${total > 0 ? Math.min(100, (value / total) * 100) : 0}%` }}
        />
      ))}
    </div>
  );
}
