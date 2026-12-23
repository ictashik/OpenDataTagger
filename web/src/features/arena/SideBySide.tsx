/** Every model's answer for every row, disagreements first. */
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { api, unwrap } from "@/api/client";
import { QueryState } from "@/components/states";
import { Table, TBody, Td, Th, THead, Tr } from "@/components/table";
import { Button } from "@/components/ui/button";
import { Picture } from "@/features/images/Picture";
import { imageUrl } from "@/features/images/spec";
import { formatCount } from "@/lib/format";
import { arenaKeys, type Answer, type Report, type Row } from "./data";

const PAGE = 50;
const clamp = "line-clamp-3 max-w-[36ch] break-words whitespace-pre-wrap";

function Given({ answer, alt }: { answer: Answer | undefined; alt: string }) {
  if (!answer) return <span className="text-muted">—</span>;
  const { status, value, correct, flag } = answer;
  if (status === "failed") return <span className="text-failed">✕ failed</span>;
  if (status === "leased")
    return <span className="text-working">● working</span>;
  if (status !== "done" && status !== "skipped") {
    return (
      <span className="text-muted">
        ○ {status === "pending" ? "queued" : status}
      </span>
    );
  }
  const picture = imageUrl(value);
  if (picture) {
    return (
      <Picture
        src={picture}
        alt={alt}
        className="size-40 min-w-24 object-contain"
      />
    );
  }
  return (
    <div className="flex items-start gap-1.5">
      {correct !== null && (
        <span className={correct ? "text-accent" : "text-failed"}>
          <span aria-hidden>{correct ? "✓" : "✕"}</span>
          <span className="sr-only">{correct ? "right:" : "wrong:"}</span>
        </span>
      )}
      <span className={clamp}>
        {value ?? (
          <span className="text-muted">
            {status === "skipped" ? "skipped" : "no answer"}
          </span>
        )}
      </span>
      {flag !== null && <span className="text-attention">flagged</span>}
    </div>
  );
}

function Detail({
  row,
  report,
  pictures,
}: {
  row: Row;
  report: Report;
  pictures: boolean;
}) {
  return (
    // Pictures sit beside each other under the row's data; text answers beside it.
    <div className={pictures ? "grid gap-3" : "grid gap-3 lg:grid-cols-2"}>
      <dl className="grid content-start gap-2">
        {Object.entries(row.data).map(([name, value]) => (
          <div key={name}>
            <dt className="text-[11px] text-muted">{name}</dt>
            <dd className="font-sans break-words whitespace-pre-wrap">
              {value || "(empty)"}
            </dd>
          </div>
        ))}
      </dl>
      <dl
        className={
          pictures
            ? "grid grid-cols-[repeat(auto-fit,minmax(18rem,1fr))] items-start gap-3"
            : "grid content-start gap-2"
        }
      >
        {report.contenders.map((contender) => {
          const answer = row.answers.find((a) => a.run_id === contender.run_id);
          const picture = imageUrl(answer?.value);
          return (
            <div key={contender.run_id}>
              <dt className="text-[11px] text-muted">{contender.label}</dt>
              <dd className="font-sans break-words whitespace-pre-wrap">
                {picture ? (
                  <Picture
                    src={picture}
                    alt={`Row ${row.row + 1}, ${contender.label}, large`}
                    className="max-h-[32rem] max-w-full rounded-md border border-line"
                  />
                ) : (
                  (answer?.value ?? "no answer")
                )}
                {answer?.explanation && (
                  <span className="block text-muted">{answer.explanation}</span>
                )}
              </dd>
            </div>
          );
        })}
      </dl>
    </div>
  );
}

export function SideBySide({ report }: { report: Report }) {
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<number | null>(null);
  const rows = useQuery({
    queryKey: arenaKeys.rows(report.id, offset, report.finished),
    queryFn: () =>
      unwrap(
        api.GET("/api/arenas/{arena_id}/rows", {
          params: {
            path: { arena_id: report.id },
            query: { offset, limit: PAGE },
          },
        }),
      ),
    placeholderData: keepPreviousData,
    refetchInterval: report.finished ? false : 3_000,
  });
  const span = 2 + report.contenders.length + (report.comparison ? 0 : 1);
  const pictures = report.contenders.some((c) => c.image_model);

  return (
    <section aria-label="Rows side by side" className="grid gap-2">
      <h2 className="font-sans font-semibold">Rows side by side</h2>
      <p className="text-muted">
        {pictures
          ? "One picture per model for each row. Open a row’s number to see them large."
          : report.comparison
            ? "Rows where the models disagree come first."
            : "Rows where the models disagree, or one is wrong, come first."}
      </p>
      <QueryState query={rows}>
        {({ total, rows: page }) => (
          <>
            <Table aria-label="Answers by row">
              <THead>
                <Tr>
                  <Th>Row</Th>
                  <Th>Data</Th>
                  {!report.comparison && <Th>Right answer</Th>}
                  {report.contenders.map((contender) => (
                    <Th key={contender.run_id}>{contender.label}</Th>
                  ))}
                </Tr>
              </THead>
              <TBody>
                {page.map((row) => (
                  <Fragment key={row.row}>
                    <Tr>
                      <Td>
                        <button
                          type="button"
                          aria-expanded={open === row.row}
                          onClick={() =>
                            setOpen(open === row.row ? null : row.row)
                          }
                          className="rounded whitespace-nowrap underline underline-offset-2 tabular-nums"
                        >
                          {formatCount(row.row + 1)}
                        </button>
                        {row.differs && (
                          <span className="block text-attention">differs</span>
                        )}
                      </Td>
                      <Td>
                        <span className={`${clamp} font-sans`}>
                          {Object.values(row.data).join(" · ")}
                        </span>
                      </Td>
                      {!report.comparison && (
                        <Td>
                          {row.gold === null ? (
                            <span className="text-muted">—</span>
                          ) : (
                            <span className={clamp}>{row.gold}</span>
                          )}
                          {row.source === "agent" && (
                            <span className="block text-attention">
                              agent label
                            </span>
                          )}
                        </Td>
                      )}
                      {report.contenders.map((contender) => (
                        <Td key={contender.run_id}>
                          <Given
                            answer={row.answers.find(
                              (a) => a.run_id === contender.run_id,
                            )}
                            alt={`Row ${row.row + 1}, ${contender.label}`}
                          />
                        </Td>
                      ))}
                    </Tr>
                    {open === row.row && (
                      <Tr>
                        <Td colSpan={span} className="bg-panel">
                          <Detail
                            row={row}
                            report={report}
                            pictures={pictures}
                          />
                        </Td>
                      </Tr>
                    )}
                  </Fragment>
                ))}
              </TBody>
            </Table>
            {total > PAGE && (
              <div className="flex items-center gap-2 tabular-nums">
                <Button
                  size="sm"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE))}
                >
                  Previous
                </Button>
                <span className="text-muted">
                  {formatCount(offset + 1)}–
                  {formatCount(Math.min(offset + PAGE, total))} of{" "}
                  {formatCount(total)}
                </span>
                <Button
                  size="sm"
                  disabled={offset + PAGE >= total}
                  onClick={() => setOffset(offset + PAGE)}
                >
                  Next
                </Button>
              </div>
            )}
          </>
        )}
      </QueryState>
    </section>
  );
}
