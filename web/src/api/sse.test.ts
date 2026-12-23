import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { openEventStream } from "./sse";

class FakeEventSource {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 2;
  static all: FakeEventSource[] = [];
  readyState = 0;
  closed = false;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  private listeners = new Map<string, (event: MessageEvent<string>) => void>();

  constructor(readonly url: string) {
    FakeEventSource.all.push(this);
  }
  addEventListener(name: string, listener: (event: MessageEvent<string>) => void) {
    this.listeners.set(name, listener);
  }
  emit(name: string, data: string, lastEventId = "") {
    this.listeners.get(name)?.({ data, lastEventId } as MessageEvent<string>);
  }
  fail(readyState: number) {
    this.readyState = readyState;
    this.onerror?.();
  }
  close() {
    this.closed = true;
    this.readyState = FakeEventSource.CLOSED;
  }
}

type Events = { cells: { seq: number }; summary: { status: string } };

beforeEach(() => {
  FakeEventSource.all = [];
  vi.useFakeTimers();
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("fetch", async () => new Response("{}"));
});
afterEach(() => vi.useRealTimers());

function open(since?: number) {
  const seen: unknown[] = [];
  const statuses: string[] = [];
  const close = openEventStream<Events>({
    path: "/api/runs/r1/events",
    since,
    on: { cells: (data) => seen.push(data), summary: (data) => seen.push(data) },
    onStatus: (status) => statuses.push(status),
  });
  return { seen, statuses, close, latest: () => FakeEventSource.all.at(-1)! };
}

describe("openEventStream", () => {
  it("delivers each named event as parsed JSON", () => {
    const { seen, latest } = open();
    latest().emit("cells", '{"seq":7}', "7");
    latest().emit("summary", '{"status":"running"}', "7");
    expect(seen).toEqual([{ seq: 7 }, { status: "running" }]);
    expect(latest().url).toBe("/api/runs/r1/events");
  });

  it("starts from `since`, including 0", () => {
    expect(open(0).latest().url).toBe("/api/runs/r1/events?since=0");
  });

  it("leaves a short drop to the browser", () => {
    const { statuses, latest } = open();
    latest().fail(FakeEventSource.CONNECTING);
    vi.advanceTimersByTime(60_000);
    expect(FakeEventSource.all).toHaveLength(1);
    expect(statuses.at(-1)).toBe("retrying");
  });

  it("reopens from the last id when the browser gives up", () => {
    const { latest } = open(3);
    latest().emit("cells", '{"seq":9}', "9");
    latest().fail(FakeEventSource.CLOSED);
    vi.advanceTimersByTime(999);
    expect(FakeEventSource.all).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(latest().url).toBe("/api/runs/r1/events?since=9");

    // Waits longer each time.
    latest().fail(FakeEventSource.CLOSED);
    vi.advanceTimersByTime(1_999);
    expect(FakeEventSource.all).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(FakeEventSource.all).toHaveLength(3);
  });

  it("skips an event that is not JSON without moving past it", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { seen, latest } = open();
    latest().emit("cells", '{"seq":1}', "1");
    latest().emit("cells", "{broken", "2");
    latest().fail(FakeEventSource.CLOSED);
    vi.advanceTimersByTime(1_000);
    expect(seen).toEqual([{ seq: 1 }]);
    expect(latest().url).toBe("/api/runs/r1/events?since=1");
  });

  it("stays closed after close()", () => {
    const { close, latest } = open();
    latest().fail(FakeEventSource.CLOSED);
    close();
    vi.advanceTimersByTime(60_000);
    expect(FakeEventSource.all).toHaveLength(1);
  });
});
