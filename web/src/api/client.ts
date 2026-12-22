/**
 * The only way the app talks to the server (with ./sse.ts).
 *
 * Types come from ./schema.d.ts, which `make api-types` generates from the
 * FastAPI app. It is not committed and must never be written by hand.
 *
 *   const { data } = await api.GET("/api/runs/{run_id}", { params: { path: { run_id } } });
 *
 * Every call throws ApiError on a failure, so `data` is set when it returns:
 * wrap it in `unwrap` inside a TanStack Query function.
 */
import createClient from "openapi-fetch";
import type { paths } from "./schema";

export type { components, paths } from "./schema";

export class ApiError extends Error {
  /** HTTP status; 0 when the server could not be reached. */
  readonly status: number;
  readonly body: unknown;

  constructor(status: number, message: string, body?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

const LOGIN_PATH = "/api/auth/login";
const unauthorizedListeners = new Set<() => void>();

/** Called when the session is missing or has expired. Returns the unsubscribe. */
export function onUnauthorized(listener: () => void): () => void {
  unauthorizedListeners.add(listener);
  return () => unauthorizedListeners.delete(listener);
}

/** FastAPI puts a string, or a list of validation problems, in `detail`. */
function messageFrom(body: unknown, response: Response): string {
  const detail = (body as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => (item as { msg?: unknown }).msg)
      .filter((msg): msg is string => typeof msg === "string");
    if (messages.length > 0) return messages.join("; ");
  }
  return `The server answered ${response.status}${response.statusText ? ` ${response.statusText}` : ""}.`;
}

async function send(request: Request): Promise<Response> {
  let response: Response;
  try {
    response = await globalThis.fetch(request);
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new ApiError(0, "Cannot reach the server.");
  }
  if (response.ok) return response;

  const body: unknown = await response.json().catch(() => undefined);
  // A wrong token on the login form is that form's error, not a lost session.
  if (response.status === 401 && new URL(request.url).pathname !== LOGIN_PATH) {
    unauthorizedListeners.forEach((listener) => listener());
  }
  throw new ApiError(response.status, messageFrom(body, response), body);
}

const origin = window.location.origin;

/** Typed client for the routes in the server's OpenAPI document. */
export const api = createClient<paths>({ baseUrl: origin, credentials: "same-origin", fetch: send });

/** `queryFn: () => unwrap(api.GET("/api/projects"))` */
export async function unwrap<T>(call: Promise<{ data?: T }>): Promise<T> {
  return (await call).data as T;
}

/**
 * Untyped escape hatch for a route the generated types do not have yet.
 * Prefer `api`.
 */
export async function request<T = unknown>(
  method: "GET" | "POST" | "PATCH" | "DELETE",
  path: `/api/${string}`,
  body?: unknown,
): Promise<T> {
  const response = await send(
    new Request(new URL(path, origin), {
      method,
      credentials: "same-origin",
      headers: body === undefined ? {} : { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    }),
  );
  const text = await response.text();
  return (text ? JSON.parse(text) : undefined) as T;
}
