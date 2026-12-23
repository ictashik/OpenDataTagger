/** For the tests of the project and column screens: answers by "METHOD /path". */
import { vi } from "vitest";

export interface Call {
  method: string;
  path: string;
  search: string;
  body: unknown;
}

type Answer = unknown | ((call: Call) => unknown);

/**
 * jsdom's files cannot go into a real request body, so this records what an
 * upload appends instead.
 */
export function fakeFormData(): [string, unknown][] {
  const appended: [string, unknown][] = [];
  vi.stubGlobal(
    "FormData",
    class {
      append(name: string, value: unknown) {
        appended.push([name, value]);
      }
    },
  );
  return appended;
}

/** Unknown requests get a 404. A `Response` is sent as it is. */
export function fakeApi(routes: Record<string, Answer>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    const url = new URL(request.url);
    const text = await request.clone().text();
    let body: unknown = text;
    try {
      body = JSON.parse(text);
    } catch {
      // not JSON: an upload
    }
    const call = { method: request.method, path: url.pathname, search: url.search, body };
    calls.push(call);
    const key = `${call.method} ${call.path}`;
    if (!(key in routes)) return Response.json({ detail: `no fake for ${key}` }, { status: 404 });
    const answer = routes[key];
    const result = typeof answer === "function" ? (answer as (c: Call) => unknown)(call) : answer;
    return result instanceof Response ? result : Response.json(result);
  });
  return calls;
}

export const project = {
  id: "p1",
  name: "Field notes",
  mode: "text",
  context_columns: null,
  allowed_machines: null,
  created_at: "2026-01-01T00:00:00+00:00",
  updated_at: "2026-01-01T00:00:00+00:00",
  dataset: {
    id: "d1",
    filename: "notes.csv",
    columns: ["title", "notes"],
    row_count: 3,
    sha256: "0",
    created_at: "2026-01-01T00:00:00+00:00",
  },
  column_count: 0,
  run_count: 0,
  latest_run: null,
};

export const column = (id: string, name: string, spec: Record<string, unknown> = {}) => ({
  id,
  name,
  position: 0,
  archived: false,
  version: 1,
  version_id: `${id}-v1`,
  spec: {
    name,
    prompt: `Say ${name}`,
    type: "text",
    options: [],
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
    ...spec,
  },
});

export const machine = (name: string, fields: Record<string, unknown> = {}) => ({
  id: `m-${name}`,
  host_id: `h-${name}`,
  name,
  trusted: true,
  drained: false,
  healthy: true,
  slots: 1,
  models: ["tiny:1b"],
  context_length: 8192,
  version: "1.0",
  seen_at: null,
  ...fields,
});

export const host = (name: string, machines: unknown[], fields: Record<string, unknown> = {}) => ({
  id: `h-${name}`,
  name,
  kind: "ollama",
  base_url: "http://127.0.0.1:1",
  max_concurrency: 1,
  enabled: true,
  created_at: "2026-01-01T00:00:00+00:00",
  machines,
  ...fields,
});
