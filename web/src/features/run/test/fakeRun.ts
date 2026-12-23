/** An invented run for tests: an in-memory API and event stream. */
import { vi } from "vitest";
import type { components } from "@/api/client";

type Cell = components["schemas"]["CellView"];
type Run = components["schemas"]["RunSummary"];
type Column = components["schemas"]["ColumnOut"];

export function cell(rowIdx: number, column: number, over: Partial<Cell> = {}): Cell {
  return {
    id: rowIdx * 2 + column + 1,
    row_idx: rowIdx,
    column_id: `col-${column}`,
    status: "done",
    blocked: false,
    value: "yes",
    effective_value: "yes",
    explanation: "Because.",
    machine: "box-a",
    model: "tiny",
    prompt_tokens: 12,
    completion_tokens: 3,
    elapsed_ms: 900,
    tries: 1,
    error: null,
    seq: 1,
    flag: null,
    review: null,
    ...over,
  };
}

function column(index: number, name: string, type: Column["spec"]["type"]): Column {
  return {
    id: `col-${index}`,
    name,
    position: index,
    archived: false,
    version: 1,
    version_id: `v-${index}`,
    spec: {
      name,
      prompt: "…",
      type,
      options: type === "category" ? ["low", "high"] : [],
      minimum: null,
      maximum: null,
      json_schema: null,
      context: null,
      condition: null,
      explain: true,
      think: "off",
      max_tokens: null,
      temperature: 0,
      extra: {},
    },
  };
}

export class FakeEventSource {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 2;
  static all: FakeEventSource[] = [];
  readyState = 1;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  private listeners = new Map<string, (event: MessageEvent<string>) => void>();

  constructor(readonly url: string) {
    FakeEventSource.all.push(this);
  }
  addEventListener(name: string, listener: (event: MessageEvent<string>) => void) {
    this.listeners.set(name, listener);
  }
  emit(name: string, data: unknown) {
    this.listeners.get(name)?.({ data: JSON.stringify(data), lastEventId: "" } as MessageEvent<string>);
  }
  close() {
    this.readyState = 2;
  }
}

export interface Sent {
  method: string;
  path: string;
  query: URLSearchParams;
  body: unknown;
}

export interface FakeRunOptions {
  rows?: number;
  cells?: Cell[];
  status?: Run["status"];
  wait_reason?: string | null;
  /** The project got a new upload and new columns after the run started. */
  projectChanged?: boolean;
  /** The summary's newest change; by default the highest `seq` of the cells. */
  lastSeq?: number;
  /** Columns with replies cut off at the token limit. */
  cutOff?: Run["cut_off"];
  /** What the one attempt of every cell reasoned; by default nothing. */
  thinking?: { text: string; chars: number };
}

export function fakeRun({
  rows = 3,
  cells,
  status = "running",
  wait_reason = null,
  projectChanged = false,
  lastSeq,
  cutOff = [],
  thinking,
}: FakeRunOptions = {}) {
  const all =
    cells ??
    Array.from({ length: rows }, (_, row) => [cell(row, 0), cell(row, 1, { value: "low", effective_value: "low" })]).flat();
  const count = (wanted: Cell["status"]) => all.filter((c) => c.status === wanted).length;
  const summary = (): Run => ({
    id: "r1",
    project_id: "p1",
    project_name: "Fruit",
    number: 7,
    status,
    wait_reason,
    counts: {
      total: all.length,
      pending: count("pending"),
      leased: count("leased"),
      done: count("done"),
      skipped: count("skipped"),
      failed: count("failed"),
      blocked: 0,
      cancelled: count("cancelled"),
    },
    needs_review: all.filter((c) => c.flag && !c.review).length,
    cut_off: cutOff,
    rate_per_min: 41,
    eta_seconds: 600,
    started_at: "2026-01-02T00:00:00+00:00",
    finished_at: null,
    machines: [],
    last_seq: lastSeq ?? Math.max(0, ...all.map((c) => c.seq)),
  });
  const columns = [column(0, "is_fruit", "bool"), column(1, "size", "category")];
  const sent: Sent[] = [];
  let seq = 100;

  const rowsOf = (filter: string) => {
    const wanted = all.filter((c) =>
      filter === "failed" ? c.status === "failed" : filter === "flagged" ? c.flag : true,
    );
    return [...new Set(wanted.map((c) => c.row_idx))].sort((a, b) => a - b);
  };
  const inputRows = (query: URLSearchParams, name: string, value: (row: number) => string) => {
    const offset = Number(query.get("offset"));
    const limit = Number(query.get("limit"));
    const found = Array.from({ length: Math.max(0, Math.min(limit, rows - offset)) }, (_, i) => ({
      idx: offset + i,
      data: { [name]: value(offset + i) },
    }));
    return { total: rows, offset, columns: [name], rows: found };
  };
  const change = (id: number, over: Partial<Cell>) => {
    const index = all.findIndex((c) => c.id === id);
    all[index] = { ...all[index], ...over, seq: ++seq };
    return all[index];
  };

  function reply(path: string, query: URLSearchParams, body: unknown): unknown {
    let match;
    if (path === "/api/runs/r1") return summary();
    if (path === "/api/runs/r1/columns")
      return {
        inputs: ["name"],
        outputs: columns.map(({ id, version_id, spec }) => ({ id, version_id, spec })),
      };
    if (path === "/api/runs/r1/data") return inputRows(query, "name", (row) => `item ${row + 1}`);
    if (path === "/api/runs/r1/rows") {
      const found = rowsOf(query.get("filter") ?? "all");
      const from = Number(query.get("offset"));
      return { total: found.length, row_idx: found.slice(from, from + Number(query.get("limit"))) };
    }
    if (path === "/api/runs/r1/cells") {
      const from = Number(query.get("row_from"));
      const to = Number(query.get("row_to"));
      return all.filter((c) => c.row_idx >= from && c.row_idx <= to);
    }
    if ((match = /^\/api\/runs\/r1\/(pause|resume|stop|retry-failed)$/.exec(path))) {
      status = match[1] === "pause" ? "paused" : match[1] === "stop" ? "stopped" : "running";
      return summary();
    }
    if (path === "/api/projects/p1")
      return {
        id: "p1",
        name: "Fruit",
        mode: "text",
        context_columns: null,
        allowed_machines: null,
        created_at: "",
        updated_at: "",
        dataset: {
          id: projectChanged ? "d2" : "d1",
          filename: "f.csv",
          columns: [projectChanged ? "title" : "name"],
          row_count: rows,
          sha256: "",
          created_at: "2026-01-01T00:00:00+00:00",
        },
        column_count: 2,
        run_count: 1,
        latest_run: null,
      };
    if (path === "/api/projects/p1/columns")
      return projectChanged ? [column(0, "renamed_since", "text")] : columns;
    if (path === "/api/projects/p1/rows")
      return projectChanged
        ? inputRows(query, "title", (row) => `newer upload ${row + 1}`)
        : inputRows(query, "name", (row) => `item ${row + 1}`);
    if (path === "/api/projects/p1/runs")
      return [{ ...summary(), models: ["tiny"], sample_rows: null, priority: 0, created_at: "" }];
    if (path === "/api/projects") return [];
    if ((match = /^\/api\/cells\/(\d+)$/.exec(path))) {
      const found = all.find((c) => c.id === Number(match![1]))!;
      const spec = columns.find((c) => c.id === found.column_id)!.spec;
      return {
        ...found,
        run_id: "r1",
        attempts: [
          { id: 1, host_id: "h", served_by: found.machine, model: "tiny", started_at: "2026-01-02T00:00:00+00:00", elapsed_ms: 900, outcome: "ok", error: null, prompt_tokens: 12, completion_tokens: 3, thinking: thinking?.text ?? null, thinking_chars: thinking?.chars ?? null },
        ],
        prompt: {
          messages: [{ role: "user", content: `About item ${found.row_idx + 1}` }],
          schema: {
            type: "object",
            properties: {
              answer: { type: "string", enum: spec.type === "bool" ? ["yes", "no"] : spec.options },
            },
          },
        },
      };
    }
    if ((match = /^\/api\/cells\/(\d+)\/review$/.exec(path))) {
      const { action, value } = body as { action: "accept" | "edit" | "reject"; value?: string };
      const old = all.find((c) => c.id === Number(match![1]))!;
      return change(old.id, {
        review: { action, value: value ?? null },
        effective_value: action === "edit" ? value! : action === "reject" ? "" : old.value,
      });
    }
    if ((match = /^\/api\/cells\/(\d+)\/rerun$/.exec(path)))
      return change(Number(match[1]), { status: "pending", value: null, effective_value: null, review: null });
    return undefined;
  }

  FakeEventSource.all = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("fetch", async (request: Request) => {
    const url = new URL(request.url);
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text ? JSON.parse(text) : undefined;
    sent.push({ method: request.method, path: url.pathname, query: url.searchParams, body });
    const found = reply(url.pathname, url.searchParams, body);
    return found === undefined
      ? new Response(JSON.stringify({ detail: "no such thing" }), { status: 404 })
      : new Response(JSON.stringify(found), { headers: { "content-type": "application/json" } });
  });
  // jsdom lays nothing out; the grid needs a size to draw into.
  vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(1000);
  vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(600);

  return {
    sent,
    posts: () => sent.filter((s) => s.method !== "GET"),
    stream: () => FakeEventSource.all[FakeEventSource.all.length - 1],
    change,
  };
}
