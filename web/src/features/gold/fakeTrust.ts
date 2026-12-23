/** A small server with memory for the gold and arena tests. Invented data only. */
import { column, fakeApi, host, machine, project } from "@/features/projects/fakeApi";

export const ROWS = 8;
export const data = (row: number) => ({ title: `item ${row + 1}`, notes: `note ${row + 1}` });
const NOW = "2026-01-01T00:00:00+00:00";

export interface Label {
  row: number;
  value: string;
  source: "human" | "agent";
}

export interface Options {
  spec?: Record<string, unknown>;
  labels?: Label[];
  /** What the two contenders answer per row, and whether they have finished. */
  answers?: [string, string];
  status?: "running" | "waiting" | "finished";
}

const MODELS = ["sharp:7b", "blunt:1b"];

export function fakeTrust({
  spec = { type: "bool" },
  labels = [],
  answers = ["yes", "no"],
  status = "finished",
}: Options = {}) {
  const gold = new Map(labels.map((label) => [label.row, label]));
  const found = { ...project, column_count: 1, dataset: { ...project.dataset, row_count: ROWS } };
  let arenaModels: string[] = [];
  let arenaRows: number[] = [];

  const scores = (answer: string, source: string) => {
    const scored = arenaRows.map((row) => gold.get(row)).filter((l) => l?.source === source);
    if (scored.length === 0) return null;
    const correct = scored.filter((l) => l?.value === answer).length;
    return {
      n: scored.length,
      answered: scored.length,
      failed: 0,
      correct,
      accuracy: correct / scored.length,
      interval: [0.1, 0.9],
      kappa: null,
      confusion: scored.map((l) => ({ gold: l!.value, answer, count: 1 })),
      mae: null,
      flagged: 0,
      accuracy_unflagged: correct / scored.length,
    };
  };

  const report = () => {
    const contenders = arenaModels.map((model, index) => ({
      label: model,
      run_id: `run-${index}`,
      models: [model],
      column_version_id: "c1-v1",
      version: 1,
      status,
      wait_reason: status === "waiting" ? "no machine has the model" : null,
      total: arenaRows.length,
      done: status === "finished" ? arenaRows.length : 0,
      failed: 0,
      answered: status === "finished" ? arenaRows.length : 0,
      flagged: 0,
      seconds_per_cell: 0.5,
      tokens_per_cell: 20,
      projected_seconds: 4,
      human: scores(answers[index] ?? "", "human"),
      agent: scores(answers[index] ?? "", "agent"),
    }));
    contenders.sort((a, b) => (b.human?.accuracy ?? 0) - (a.human?.accuracy ?? 0));
    const sources = arenaRows.map((row) => gold.get(row)?.source);
    return {
      id: "a1",
      project_id: "p1",
      column_id: "c1",
      column: "keep",
      type: String(spec.type),
      options: (spec.options as string[] | undefined) ?? [],
      dataset_id: "d1",
      dataset_rows: ROWS,
      rows: arenaRows.length,
      human_gold: sources.filter((s) => s === "human").length,
      agent_gold: sources.filter((s) => s === "agent").length,
      comparison: sources.every((s) => s === undefined),
      finished: status === "finished",
      created_at: NOW,
      contenders,
    };
  };

  const calls = fakeApi({
    "GET /api/projects": [found],
    "GET /api/projects/p1": found,
    "GET /api/projects/p1/columns": [column("c1", "keep", { prompt: "Keep this?", ...spec })],
    "GET /api/projects/p1/rows": (call: { search: string }) => {
      const offset = Number(new URLSearchParams(call.search).get("offset"));
      return {
        total: ROWS,
        offset,
        columns: ["title", "notes"],
        rows: [{ idx: offset, data: data(offset) }],
      };
    },
    "GET /api/projects/p1/gold": () => ({
      dataset_id: "d1",
      rows: ROWS,
      labelled: gold.size,
      labels: [...gold.values()].map((label) => ({ ...label, updated_at: NOW })),
      arena: gold.size
        ? {
            dataset_id: "d1",
            human: [...gold.values()].filter((l) => l.source === "human").length,
            agent: [...gold.values()].filter((l) => l.source === "agent").length,
          }
        : null,
    }),
    "GET /api/projects/p1/gold/queue": () => ({
      dataset_id: "d1",
      columns: ["title", "notes"],
      total: ROWS,
      labelled: gold.size,
      rows: [...Array(ROWS).keys()]
        .filter((row) => !gold.has(row))
        .map((row) => ({ row, data: data(row) })),
    }),
    "POST /api/projects/p1/gold": (call: { body: unknown }) => {
      const body = call.body as {
        labels?: { row: number; value: string | null }[];
        from_run?: string;
        from_column?: string;
      };
      const reply = {
        dataset_id: "d1",
        stored: 0,
        removed: 0,
        kept_human: 0,
        skipped: 0,
        rejected_count: 0,
        rejected: [] as unknown[],
      };
      if (body.from_column) {
        return Response.json(
          { detail: "the model that fills 'keep' is shown 'notes'" },
          { status: 422 },
        );
      }
      if (body.from_run) return { ...reply, stored: 3, skipped: 1 };
      for (const { row, value } of body.labels ?? []) {
        if (value === null) {
          gold.delete(row);
          reply.removed += 1;
        } else if (spec.type === "number" && Number.isNaN(Number(value))) {
          reply.rejected_count = 1;
          reply.rejected = [{ row, value, reason: "not valid number" }];
        } else {
          gold.set(row, { row, value, source: "human" });
          reply.stored += 1;
        }
      }
      return reply;
    },
    "GET /api/projects/p1/runs": [{ id: "r1", number: 1, models: ["sharp:7b"] }],
    "GET /api/hosts": [
      host("box", [machine("box-a", { models: MODELS })]),
    ],
    "GET /api/projects/p1/arenas": () => (arenaModels.length ? [report()] : []),
    "POST /api/projects/p1/arenas": (call: { body: unknown }) => {
      const body = call.body as { contenders: { models: string[] }[]; rows: number | null };
      arenaModels = body.contenders.map((c) => c.models[0] as string);
      const labelled = [...gold.keys()].sort((a, b) => a - b);
      const pool = labelled.length ? labelled : [...Array(ROWS).keys()];
      arenaRows = pool.slice(0, body.rows ?? pool.length);
      return report();
    },
    "GET /api/arenas/a1": report,
    "GET /api/arenas/a1/rows": () => ({
      total: arenaRows.length,
      rows: arenaRows.map((row) => ({
        row,
        data: data(row),
        gold: gold.get(row)?.value ?? null,
        source: gold.get(row)?.source ?? null,
        differs: true,
        answers: arenaModels.map((model, index) => ({
          run_id: `run-${index}`,
          label: model,
          cell_id: row * 2 + index,
          status: status === "finished" ? "done" : "leased",
          value: status === "finished" ? answers[index] : null,
          explanation: null,
          flag: null,
          correct:
            status === "finished" && gold.has(row) ? gold.get(row)!.value === answers[index] : null,
        })),
      })),
    }),
    "POST /api/runs/run-0/stop": { id: "run-0" },
    "POST /api/projects/p1/runs": { id: "r9" },
  });

  const posts = (path: string) =>
    calls.filter((c) => c.method === "POST" && c.path === path).map((c) => c.body);
  return { calls, gold, posts, labelPosts: () => posts("/api/projects/p1/gold") };
}
