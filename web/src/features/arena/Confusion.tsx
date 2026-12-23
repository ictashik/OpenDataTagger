/** What each model answered for each right answer (yes/no and lists). */
import { cn } from "@/lib/cn";
import { formatCount } from "@/lib/format";
import type { Report, Score } from "./data";

/** The server's word for a row without an answer. */
const NONE = "(no answer)";

function Matrix({ title, score, classes }: { title: string; score: Score; classes: string[] }) {
  const cells = score.confusion ?? [];
  const found = new Set(cells.flatMap((cell) => [cell.gold, cell.answer]));
  const all = [...classes, ...[...found].filter((value) => !classes.includes(value))];
  const golds = all.filter((value) => value !== NONE);
  const answers = all.filter((value) => value !== NONE || found.has(NONE));
  const count = (gold: string, answer: string) =>
    cells.find((cell) => cell.gold === gold && cell.answer === answer)?.count ?? 0;
  return (
    <div className="max-w-full overflow-auto">
      <table aria-label={title} className="border-collapse text-xs tabular-nums">
        <caption className="pb-1 text-left font-semibold">{title}</caption>
        <thead>
          <tr>
            <th scope="col" className="border border-line bg-panel px-2 py-1 text-left font-medium text-muted">
              right ↓ answered →
            </th>
            {answers.map((answer) => (
              <th key={answer} scope="col" className="border border-line bg-panel px-2 py-1 font-medium">
                {answer}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {golds.map((gold) => (
            <tr key={gold}>
              <th scope="row" className="border border-line bg-panel px-2 py-1 text-left font-medium">
                {gold}
              </th>
              {answers.map((answer) => {
                const n = count(gold, answer);
                return (
                  <td
                    key={answer}
                    className={cn(
                      "border border-line px-2 py-1 text-right",
                      n === 0 ? "text-muted" : gold === answer ? "bg-accent-soft font-semibold" : "bg-failed-soft",
                    )}
                  >
                    {formatCount(n)}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Confusions({ report }: { report: Report }) {
  const classes = report.type === "bool" ? ["yes", "no"] : report.options;
  const matrices = report.contenders.flatMap((contender) =>
    (["human", "agent"] as const).flatMap((source) => {
      const score = contender[source];
      if (!score?.confusion?.length) return [];
      const against = source === "agent" ? " (against agent labels)" : "";
      return [{ title: `${contender.label}${against}`, score }];
    }),
  );
  if (matrices.length === 0) return null;
  return (
    <section aria-label="Confusion" className="grid gap-2">
      <h2 className="font-sans font-semibold">Where they go wrong</h2>
      <div className="flex flex-wrap items-start gap-4">
        {matrices.map((matrix) => (
          <Matrix key={matrix.title} {...matrix} classes={classes} />
        ))}
      </div>
    </section>
  );
}
