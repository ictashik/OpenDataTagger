/** When a new run starts: now, or later (DESIGN §24). */
import { Input } from "@/components/ui/input";
import { tonight } from "./hours";

export function StartAt({
  value,
  problem,
  onChange,
}: {
  /** null: now. Else what the date and time field holds. */
  value: string | null;
  problem: string | null;
  onChange: (value: string | null) => void;
}) {
  return (
    <fieldset className="grid gap-1">
      <legend className="mb-1 font-semibold">Start</legend>
      <label className="flex items-center gap-2">
        <input type="radio" name="start" checked={value === null} onChange={() => onChange(null)} />
        Now
      </label>
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-2">
          <input
            type="radio"
            name="start"
            checked={value !== null}
            onChange={() => onChange(tonight())}
          />
          Later, at
        </label>
        <Input
          type="datetime-local"
          aria-label="Start time"
          aria-invalid={problem ? true : undefined}
          className="w-auto"
          value={value ?? ""}
          onFocus={() => value === null && onChange(tonight())}
          onChange={(e) => onChange(e.target.value)}
        />
      </div>
      {problem && (
        <p role="alert" className="text-failed">
          {problem}
        </p>
      )}
    </fieldset>
  );
}
