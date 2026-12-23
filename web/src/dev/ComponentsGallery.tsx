/**
 * Every shared component with invented data, at /dev/components. Only the dev
 * server has this page; the build leaves it out.
 */
import { useState } from "react";
import { NotBuilt } from "@/components/not-built";
import { Page } from "@/components/page";
import { Pill } from "@/components/pill";
import { ProgressBar } from "@/components/progress-bar";
import { TopBarContent, useShellProject } from "@/components/shell-slots";
import { EmptyState, ErrorState, InlineError, LoadingState } from "@/components/states";
import { CELL_STATUS, MACHINE_STATE, RUN_STATUS } from "@/components/status";
import { StatusBadge } from "@/components/status-badge";
import { DataTable } from "@/components/table";
import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Checkbox, Input, Select, Textarea } from "@/components/ui/input";
import { formatCount, formatDuration } from "@/lib/format";

const ROWS = [
  { row: 1, item: "Oat biscuit", group: "snack", answer: "no", machine: "machine-a" },
  { row: 2, item: "Lemon rice", group: "meal", answer: "yes", machine: "machine-b" },
  { row: 3, item: "Plum jam", group: "spread", answer: "yes", machine: "machine-a" },
];

export default function ComponentsGallery() {
  const [open, setOpen] = useState(false);
  useShellProject({ id: "demo", name: "foods-demo", reviewCount: 214 });

  return (
    <Page title="Components" actions={<Button variant="primary">Primary action</Button>}>
      <TopBarContent>
        <StatusBadge kind="run" status="running" />
        <ProgressBar
          label="Run progress"
          total={30_000}
          segments={[
            { value: 18_420, tone: "ok" },
            { value: 214, tone: "attention" },
          ]}
          className="w-28 shrink-0 xl:w-52"
        />
        <span>{`${formatCount(18_420)} / ${formatCount(30_000)} cells`}</span>
        <span className="text-muted max-xl:hidden">{`41 cells/min · ~${formatDuration(16_920)}`}</span>
        <span className="ml-auto" />
        <Pill tone="attention">214 to review</Pill>
        <Pill tone="failed">6 failed</Pill>
        <Button kbd="space">Pause</Button>
      </TopBarContent>

      <div className="flex flex-wrap gap-2">
        <Button>Default</Button>
        <Button variant="primary">Primary</Button>
        <Button variant="ghost">Ghost</Button>
        <Button variant="danger">Stop run</Button>
        <Button disabled>Disabled</Button>
        <Dialog open={open} onOpenChange={setOpen}>
          <DialogTrigger asChild>
            <Button>Open dialog</Button>
          </DialogTrigger>
          <DialogContent title="Stop this run?" description="Requests in flight are cancelled.">
            <div className="flex justify-end gap-2">
              <DialogClose asChild>
                <Button>Keep running</Button>
              </DialogClose>
              <Button variant="danger" onClick={() => setOpen(false)}>
                Stop run
              </Button>
            </div>
          </DialogContent>
        </Dialog>
      </div>

      {(
        [
          ["run", RUN_STATUS],
          ["cell", CELL_STATUS],
          ["machine", MACHINE_STATE],
        ] as const
      ).map(([kind, states]) => (
        <div key={kind} className="flex flex-wrap items-center gap-2">
          <span className="w-16 text-muted">{kind}</span>
          {Object.keys(states).map((status) => (
            <StatusBadge key={status} kind={kind} status={status} />
          ))}
        </div>
      ))}

      <div className="rounded-lg border border-line">
        <DataTable
          label="Example rows"
          columns={[
            { id: "row", header: "#", cell: (r) => r.row, numeric: true },
            { id: "item", header: "item", cell: (r) => r.item },
            { id: "group", header: "group", cell: (r) => r.group },
            {
              id: "answer",
              header: "is_vegan · yes/no",
              cell: (r) => (
                <span className="flex items-baseline justify-between gap-3">
                  {r.answer}
                  <small className="text-muted">{r.machine}</small>
                </span>
              ),
            },
          ]}
          rows={ROWS}
          rowKey={(r) => r.row}
        />
      </div>

      <div className="grid max-w-2xl gap-3 sm:grid-cols-2">
        <Field label="Column name" hint="Used as the header in the export.">
          {(control) => <Input {...control} defaultValue="is_vegan" />}
        </Field>
        <Field label="Answer type">
          {(control) => (
            <Select {...control} defaultValue="bool">
              <option value="bool">yes / no</option>
              <option value="category">category</option>
              <option value="number">number</option>
            </Select>
          )}
        </Field>
        <Field label="Prompt" error="A prompt is needed.">
          {(control) => <Textarea {...control} placeholder="Is {item} vegan?" />}
        </Field>
        <label className="flex items-center gap-2 self-start">
          <Checkbox defaultChecked /> Ask for an explanation
        </label>
      </div>

      <InlineError error={new Error("The column name is already used.")} />

      <div className="grid gap-2 lg:grid-cols-2">
        <div className="rounded-lg border border-line">
          <LoadingState label="Loading rows…" />
        </div>
        <div className="rounded-lg border border-line">
          <EmptyState title="No projects yet" action={<Button>Add a CSV</Button>}>
            Drop a CSV here to create one.
          </EmptyState>
        </div>
        <div className="rounded-lg border border-line">
          <ErrorState error={new Error("Cannot reach the server.")} onRetry={() => undefined} />
        </div>
        <NotBuilt task="T00">A screen that is still to come.</NotBuilt>
      </div>
    </Page>
  );
}
