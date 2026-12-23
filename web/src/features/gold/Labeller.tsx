/** One row at a time: the row's data, the question, no model's answer (§13). */
import { useState } from "react";
import { useKeyHints } from "@/components/shell-slots";
import { EmptyState, InlineError, LoadingState, QueryState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { ProgressBar } from "@/components/progress-bar";
import { useCommands } from "@/features/palette/registry";
import type { Project } from "@/features/projects/data";
import { isShortcut } from "@/features/run/grid/keyGuard";
import { useKeydown } from "@/features/run/inspector/useKeydown";
import { formatCount } from "@/lib/format";
import { ResizeSeparator, usePanelWidth } from "@/shell/ResizeSeparator";
import { AnswerControl, choicesOf } from "./AnswerControl";
import { bySource, type Column } from "./data";
import { ImportDialog } from "./ImportDialog";
import { LabelList } from "./LabelList";
import { useLabelling } from "./useLabelling";

export function Labeller({ project, column }: { project: Project; column: Column }) {
  const session = useLabelling(project.id, column.id);
  const labelsWidth = usePanelWidth("gold-labels", { min: 176, max: 480, initial: 224 });
  const [importing, setImporting] = useState(false);
  const { current, label, gold } = session;
  const choices = choicesOf(column.spec);

  useKeyHints([
    ...(column.spec.type === "bool" ? [{ keys: "Y / N", label: "yes / no" }] : []),
    ...(column.spec.type === "category" && choices.length > 0
      ? [{ keys: `1–${Math.min(9, choices.length)}`, label: "answer" }]
      : []),
    ...(choices.length === 0
      ? [{ keys: column.spec.type === "json" ? "⌘↵" : "↵", label: "save" }]
      : []),
    { keys: "J", label: "skip" },
    { keys: "K", label: "back" },
  ]);

  useKeydown((event) => {
    // Never label a row that is not on screen (still loading, or an error shows instead).
    if (!gold.data || !current) return;
    if (!isShortcut(event) || event.repeat) return;
    const key = event.key.toLowerCase();
    const choice = choices.find((c) => c.keys.includes(key));
    if (choice) session.answer(choice.value);
    else if (key === "j" || key === "arrowright") session.next();
    else if (key === "k" || key === "arrowleft") session.back();
    else return;
    event.preventDefault();
  });

  useCommands([
    { id: "gold-import", group: "Gold", label: "Import labels…", run: () => setImporting(true) },
    { id: "gold-skip", group: "Gold", label: "Skip this row", keys: "J", run: session.next },
    { id: "gold-back", group: "Gold", label: "Previous row", keys: "K", run: session.back },
  ]);

  return (
    <QueryState query={gold}>
      {({ labelled, rows, labels }) => {
        const { human, agent } = bySource(labels);
        // The person's label only: an agent's answer is a model's, and is not shown.
        const mine = label?.source === "human" ? label.value : null;
        return (
          <div className="grid gap-3">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <p className="tabular-nums" aria-live="polite">
                <strong>{formatCount(labelled)}</strong> of {formatCount(rows)} rows labelled
                <span className="text-muted">
                  {" "}
                  · {formatCount(human)} by you
                  {agent > 0 && (
                    <span className="text-attention"> · {formatCount(agent)} by an agent</span>
                  )}
                </span>
              </p>
              <ProgressBar
                label="Rows labelled"
                total={rows}
                segments={[
                  { value: human, tone: "ok" },
                  { value: agent, tone: "attention" },
                ]}
                className="w-48"
              />
              <Button className="ml-auto" onClick={() => setImporting(true)}>
                Import labels…
              </Button>
            </div>

            <div
              className="relative grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_var(--odt-panel-gold-labels)]"
              style={labelsWidth.style}
            >
              <div className="grid min-w-0 gap-3">
                {session.problem && <InlineError error={new Error(session.problem)} />}
                <InlineError error={session.error} />
                {current ? (
                  <section
                    aria-label={`Row ${current.row + 1}`}
                    className="grid gap-3 rounded-lg border border-line bg-panel p-3"
                  >
                    <div className="flex flex-wrap items-baseline gap-2">
                      <h2 className="font-sans font-semibold tabular-nums">
                        Row {formatCount(current.row + 1)}
                      </h2>
                      {session.revisiting && <span className="text-muted">seen before</span>}
                      {session.skipped > 0 && (
                        <span className="ml-auto text-muted">
                          {formatCount(session.skipped)} skipped
                        </span>
                      )}
                    </div>
                    <dl className="grid max-h-[40dvh] gap-2 overflow-auto">
                      {Object.entries(current.data).map(([name, value]) => (
                        <div key={name} className="grid gap-0.5">
                          <dt className="text-[11px] text-muted">{name}</dt>
                          <dd className="max-w-[90ch] font-sans text-sm break-words whitespace-pre-wrap">
                            {value === "" ? <span className="text-muted">(empty)</span> : value}
                          </dd>
                        </div>
                      ))}
                    </dl>
                    <div className="grid gap-2 border-t border-line pt-3">
                      <p className="max-w-[90ch] font-sans text-sm break-words whitespace-pre-wrap">
                        <span className="font-semibold">{column.name}: </span>
                        {column.spec.prompt}
                      </p>
                      {label?.source === "agent" && (
                        <p className="text-attention">
                          An agent labelled this row. Its answer is hidden; yours replaces it.
                        </p>
                      )}
                      <AnswerControl
                        key={`${current.row}-${mine ?? ""}`}
                        spec={column.spec}
                        current={mine}
                        busy={session.saving}
                        onAnswer={session.answer}
                      />
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Button disabled={!session.canBack} onClick={session.back} kbd="K">
                        Back
                      </Button>
                      <Button onClick={session.next} kbd="J">
                        {session.revisiting || label ? "Next" : "Skip"}
                      </Button>
                      {label && (
                        <Button variant="ghost" disabled={session.saving} onClick={session.remove}>
                          Remove label
                        </Button>
                      )}
                      {session.saving && (
                        <span role="status" className="text-muted">
                          Saving…
                        </span>
                      )}
                    </div>
                  </section>
                ) : session.queue.isError ? (
                  <InlineError error={session.queue.error} />
                ) : !session.finished ? (
                  <LoadingState label="Loading rows…" />
                ) : (
                  <EmptyState
                    title={session.skipped > 0 ? "No more new rows" : "Every row is labelled"}
                    action={
                      <div className="flex gap-2">
                        {session.canBack && <Button onClick={session.back}>Back</Button>}
                        {session.skipped > 0 && (
                          <Button variant="primary" onClick={session.restart}>
                            Show the skipped rows again
                          </Button>
                        )}
                      </div>
                    }
                  >
                    {session.skipped > 0
                      ? `${formatCount(session.skipped)} rows were skipped.`
                      : "Open a row in the list to change its label."}
                  </EmptyState>
                )}
              </div>
              <ResizeSeparator
                label="Labelled rows"
                panel={labelsWidth}
                side="right"
                gap={16}
                className="hidden lg:block"
              />
              <LabelList
                labels={labels}
                current={current?.row ?? null}
                onOpen={(row) => void session.open(row)}
              />
            </div>

            <ImportDialog
              project={project}
              column={column}
              open={importing}
              onClose={() => setImporting(false)}
              onImported={session.restart}
            />
          </div>
        );
      }}
    </QueryState>
  );
}
