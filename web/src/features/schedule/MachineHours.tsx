/** A machine's hours on Fleet: what they are, and the dialog that sets them. */
import { useState, type FormEvent } from "react";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Checkbox, Input } from "@/components/ui/input";
import type { components } from "@/api/client";
import { useSetHours } from "./data";
import {
  clockOf,
  closedInWords,
  DAYS,
  fromDraft,
  NIGHT,
  problemOf,
  toDraft,
  windowInWords,
  type Draft,
} from "./hours";

type Found = components["schemas"]["MachineHours"];

function Window({
  number,
  draft,
  onChange,
  onRemove,
}: {
  number: number;
  draft: Draft;
  onChange: (draft: Draft) => void;
  /** Left out for the only window. */
  onRemove?: () => void;
}) {
  const problem = problemOf(draft);
  const time = (key: "from" | "to", label: string) => (
    <label className="flex items-center gap-2">
      {label}
      <Input
        type="time"
        className="w-auto"
        aria-invalid={problem ? true : undefined}
        value={draft[key]}
        onChange={(e) => onChange({ ...draft, [key]: e.target.value })}
      />
    </label>
  );
  return (
    <fieldset className="grid gap-2 rounded-md border border-line p-2">
      <legend className="px-1 font-semibold">Window {number}</legend>
      <div className="flex flex-wrap items-center gap-3">
        {time("from", "From")}
        {time("to", "To")}
        {onRemove && (
          <Button size="sm" aria-label={`Remove window ${number}`} onClick={onRemove}>
            Remove
          </Button>
        )}
      </div>
      <div role="group" aria-label="Days it starts on" className="flex flex-wrap gap-x-3 gap-y-1">
        {DAYS.map((name, day) => (
          <label key={name} className="flex items-center gap-1">
            <Checkbox
              checked={draft.days.includes(day)}
              onChange={(e) =>
                onChange({
                  ...draft,
                  days: e.target.checked
                    ? [...draft.days, day]
                    : draft.days.filter((other) => other !== day),
                })
              }
            />
            {name}
          </label>
        ))}
      </div>
      {problem && <p className="text-failed">{problem}</p>}
    </fieldset>
  );
}

function HoursForm({ found, now, onDone }: { found: Found; now: string; onDone: () => void }) {
  const [limited, setLimited] = useState(found.hours !== null);
  const [windows, setWindows] = useState(() =>
    (found.hours?.length ? found.hours.map(toDraft) : [NIGHT]).map((draft, key) => ({
      key,
      draft,
    })),
  );
  const add = () =>
    setWindows([...windows, { key: Math.max(...windows.map((w) => w.key)) + 1, draft: NIGHT }]);
  const save = useSetHours(found.machine_id);
  const valid = !limited || windows.every(({ draft }) => problemOf(draft) === null);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!valid || save.isPending) return;
    save.mutate(limited ? windows.map(({ draft }) => fromDraft(draft)) : null, {
      onSuccess: onDone,
    });
  };

  return (
    <form onSubmit={submit} className="grid gap-3">
      <p className="text-muted">The server’s clock read {clockOf(now)}.</p>
      <fieldset className="grid gap-1">
        <legend className="mb-1 font-semibold">It takes new work</legend>
        <label className="flex items-center gap-2">
          <input type="radio" name="hours" checked={!limited} onChange={() => setLimited(false)} />
          At any time
        </label>
        <label className="flex items-center gap-2">
          <input type="radio" name="hours" checked={limited} onChange={() => setLimited(true)} />
          Only in these hours
        </label>
      </fieldset>
      {limited && (
        <>
          {windows.map(({ key, draft }, index) => (
            <Window
              key={key}
              number={index + 1}
              draft={draft}
              onChange={(changed) =>
                setWindows(windows.map((w) => (w.key === key ? { key, draft: changed } : w)))
              }
              onRemove={
                windows.length > 1
                  ? () => setWindows(windows.filter((w) => w.key !== key))
                  : undefined
              }
            />
          ))}
          <Button size="sm" className="justify-self-start" onClick={add}>
            Add a window
          </Button>
          <p className="text-muted">
            A window that ends earlier than it starts runs past midnight. 00:00 to 00:00 is the
            whole day.
          </p>
        </>
      )}
      <InlineError error={save.error} />
      <div className="flex justify-end gap-2">
        <Button onClick={onDone}>Cancel</Button>
        <Button type="submit" variant="primary" disabled={!valid || save.isPending}>
          Save
        </Button>
      </div>
    </form>
  );
}

export function MachineHours({
  label,
  found,
  now,
}: {
  label: string;
  /** Undefined until the schedule has arrived. */
  found: Found | undefined;
  now: string | undefined;
}) {
  const [open, setOpen] = useState(false);
  return (
    <span className="flex items-start gap-2">
      <span className="grid">
        <span className={found?.hours ? "max-w-[24ch]" : "whitespace-nowrap text-muted"}>
          {!found ? "—" : (found.hours?.map(windowInWords).join(", ") ?? "any time")}
        </span>
        {found?.closed && now && (
          <span className="text-attention">{closedInWords(found.closed, now)}</span>
        )}
      </span>
      <Button
        size="sm"
        disabled={!found}
        aria-label={`Hours of ${label}`}
        onClick={() => setOpen(true)}
      >
        Hours…
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent
          title={`Hours of ${label}`}
          description="Outside its hours it gets nothing new. Calls already sent finish."
        >
          {found && now && <HoursForm found={found} now={now} onDone={() => setOpen(false)} />}
        </DialogContent>
      </Dialog>
    </span>
  );
}
