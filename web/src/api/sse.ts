/**
 * Server-sent events (DESIGN §11). The browser's EventSource reconnects by
 * itself and sends `Last-Event-ID`; when it gives up (an error reply), this
 * opens a new one with `?since=<last id>`, so nothing is skipped.
 *
 * `M` maps event names to payloads, for a run:
 *   { summary: components["schemas"]["RunSummary"]; cells: { seq: number; cells: ... } }
 */
import { useEffect, useRef, useState } from "react";
import { request } from "./client";

export type StreamStatus = "connecting" | "open" | "retrying";

export interface EventStreamOptions<M> {
  path: `/api/${string}`;
  since?: string | number | null;
  on: { [K in keyof M]: (data: M[K]) => void };
  onStatus?: (status: StreamStatus) => void;
}

const MAX_DELAY_MS = 30_000;

/** Opens the stream and returns a function that closes it. */
export function openEventStream<M>({
  path,
  since = null,
  on,
  onStatus,
}: EventStreamOptions<M>): () => void {
  let lastId = since === null ? "" : String(since);
  let source: EventSource | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let delay = 1_000;
  let closed = false;

  const connect = () => {
    const separator = path.includes("?") ? "&" : "?";
    const url = lastId ? `${path}${separator}since=${encodeURIComponent(lastId)}` : path;
    onStatus?.("connecting");
    const current = new EventSource(url);
    source = current;

    current.onopen = () => {
      delay = 1_000;
      onStatus?.("open");
    };

    for (const [name, handler] of Object.entries(on) as [string, (data: unknown) => void][]) {
      current.addEventListener(name, (event) => {
        const message = event as MessageEvent<string>;
        let data: unknown;
        try {
          data = JSON.parse(message.data);
        } catch {
          console.error(`Ignored a "${name}" event that was not JSON.`);
          return;
        }
        handler(data);
        if (message.lastEventId) lastId = message.lastEventId;
      });
    }

    current.onerror = () => {
      onStatus?.("retrying");
      if (current.readyState !== EventSource.CLOSED) return; // the browser retries
      current.close();
      // EventSource hides the status. An ordinary request shows a lost session.
      void request("GET", "/api/status").catch(() => undefined);
      if (closed) return;
      timer = setTimeout(connect, delay);
      delay = Math.min(delay * 2, MAX_DELAY_MS);
    };
  };

  connect();
  return () => {
    closed = true;
    clearTimeout(timer);
    source?.close();
  };
}

/**
 * Subscribes while mounted. Pass `null` as the path to stay disconnected. The
 * event names must not change while the path stays the same; the handlers may.
 */
export function useEventStream<M>(
  path: `/api/${string}` | null,
  on: EventStreamOptions<M>["on"],
  since?: string | number | null,
): StreamStatus {
  const [status, setStatus] = useState<StreamStatus>("connecting");
  const handlers = useRef(on);
  const start = useRef(since);
  useEffect(() => {
    handlers.current = on;
    start.current = since;
  });

  useEffect(() => {
    if (path === null) return;
    const stable = {} as EventStreamOptions<M>["on"];
    for (const name of Object.keys(handlers.current) as (keyof M)[]) {
      stable[name] = (data) => handlers.current[name](data);
    }
    return openEventStream<M>({ path, since: start.current, on: stable, onStatus: setStatus });
  }, [path]);

  return status;
}
