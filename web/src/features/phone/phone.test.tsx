import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fakeApi } from "@/features/projects/fakeApi";
import { renderApp } from "@/test/renderApp";
import { setViewport } from "@/test/viewport";
import { onlyThisComputer, pairingLink } from "./pairing";

const counts = { total: 10, pending: 3, leased: 0, done: 5, skipped: 1, failed: 1, blocked: 0, cancelled: 0 };
const run = {
  id: "r1",
  project_id: "p1",
  project_name: "Field notes",
  number: 2,
  status: "running",
  wait_reason: null,
  counts,
  needs_review: 0,
  cut_off: [],
  rate_per_min: 6,
  eta_seconds: 90,
  machines: [{ id: "m", name: "alpha", state: "working", in_flight: 1, slots: 1, rate_per_min: 6 }],
};

class FakeEventSource {
  static last: FakeEventSource | null = null;
  static CLOSED = 2;
  readyState = 0;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  listeners = new Map<string, (event: MessageEvent) => void>();
  constructor(readonly url: string) {
    FakeEventSource.last = this;
  }
  addEventListener(name: string, listener: (event: MessageEvent) => void) {
    this.listeners.set(name, listener);
  }
  close() {}
  emit(name: string, data: unknown) {
    this.listeners.get(name)?.({ data: JSON.stringify(data), lastEventId: "" } as MessageEvent);
  }
}

beforeEach(() => {
  setViewport(390);
  FakeEventSource.last = null;
  vi.stubGlobal("EventSource", FakeEventSource);
});

describe("phone run list", () => {
  it("shows going runs first, with what needs a person", async () => {
    fakeApi({
      "GET /api/status": {
        engine_running: false,
        runs: [
          { ...run, id: "old", number: 1, status: "finished", attention: false },
          { ...run, id: "r1", status: "waiting", wait_reason: "no trusted machine", attention: true },
        ],
      },
    });
    renderApp("/runs");
    expect(await screen.findByText("no trusted machine")).toBeInTheDocument();
    const links = screen.getAllByRole("link", { name: /Field notes/ });
    expect(links[0]).toHaveAttribute("href", "/runs/r1");
    expect(screen.getByText(/The engine is not running/)).toBeInTheDocument();
  });
});

describe("phone run status", () => {
  it("follows the summaries only, and pauses and resumes", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/runs/r1": run,
      "POST /api/runs/r1/pause": { ...run, status: "paused" },
    });
    renderApp("/runs/r1");
    expect(await screen.findByText("60%")).toBeInTheDocument();
    await waitFor(() => expect(FakeEventSource.last).not.toBeNull());
    expect(FakeEventSource.last!.url).toBe(
      `/api/runs/r1/events?since=${Number.MAX_SAFE_INTEGER}`,
    );
    FakeEventSource.last!.emit("summary", { ...run, counts: { ...counts, done: 7 } });
    expect(await screen.findByText("80%")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Pause" }));
    expect(await screen.findByRole("button", { name: "Resume" })).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/api/runs/r1/pause")).toBe(true);
  });

  it("asks before stopping, and retries failed cells", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/runs/r1": run,
      "POST /api/runs/r1/stop": { ...run, status: "stopped" },
      "POST /api/runs/r1/retry-failed": run,
    });
    renderApp("/runs/r1");
    await user.click(await screen.findByRole("button", { name: "Retry 1 failed" }));
    await user.click(screen.getByRole("button", { name: "Stop" }));
    expect(calls.some((c) => c.path.endsWith("/stop"))).toBe(false);
    await user.click(screen.getByRole("button", { name: "Yes, stop it" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/stop"))).toBe(true));
  });

  it("says which columns were cut off at the token limit", async () => {
    fakeApi({ "GET /api/runs/r1": { ...run, cut_off: [{ column: "tone", cells: 1200 }] } });
    renderApp("/runs/r1");
    expect(await screen.findByText(/Cut off at the token limit/)).toHaveTextContent(
      /1,200 cells of tone\. Raise max_tokens or lower thinking/,
    );
  });

  it("says why a run waits and what to do", async () => {
    fakeApi({
      "GET /api/runs/r1": { ...run, status: "waiting", wait_reason: "no trusted machine" },
    });
    renderApp("/runs/r1");
    expect(await screen.findByRole("alert")).toHaveTextContent(/no trusted machine.*open Fleet/);
  });
});

describe("pairing", () => {
  it("shows a QR code of the one-time link, and warns about a loopback address", async () => {
    setViewport(1440);
    const user = userEvent.setup();
    fakeApi({
      "GET /api/projects": [],
      "GET /api/status": { engine_running: true, runs: [] },
      "POST /api/auth/pair": () => ({
        code: "ABCDE-FGHJK",
        expires_at: new Date(Date.now() + 300_000).toISOString(),
      }),
    });
    renderApp("/projects");
    await user.click(await screen.findByRole("button", { name: "Connect a phone" }));
    expect(await screen.findByRole("img", { name: "QR code of the sign-in link" })).toBeInTheDocument();
    expect(screen.getByText("ABCDE-FGHJK")).toBeInTheDocument();
    expect(screen.getByText(/A phone cannot open this address/)).toBeInTheDocument();
    const address = screen.getByRole("textbox", { name: "Address the phone can reach" });
    await user.clear(address);
    await user.type(address, "http://odt.example:8600");
    expect(screen.queryByText(/A phone cannot open this address/)).toBeNull();
    expect(screen.getByText("http://odt.example:8600/login#code=ABCDE-FGHJK")).toBeInTheDocument();
  });

  it("builds the link and knows which addresses are this computer's", () => {
    expect(pairingLink("https://odt.example/x", "AB")).toBe("https://odt.example/login#code=AB");
    expect(pairingLink("odt", "AB")).toBeNull();
    expect(pairingLink("ftp://odt.example", "AB")).toBeNull();
    for (const local of ["http://localhost:1", "http://127.0.0.1", "http://[::1]:8600"]) {
      expect(onlyThisComputer(local)).toBe(true);
    }
    expect(onlyThisComputer("http://odt.example")).toBe(false);
  });
});
