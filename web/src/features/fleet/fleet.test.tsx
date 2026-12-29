import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { fakeApi, host, machine } from "@/features/projects/fakeApi";
import { FakeEventSource } from "@/features/run/test/fakeRun";
import { renderApp } from "@/test/renderApp";
import { commonVersion, type Machine } from "./data";

describe("fleet", () => {
  it("trusts a machine only after saying what that means", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/hosts": [host("a", [machine("a", { trusted: false })])],
      "PATCH /api/machines/m-a": machine("a"),
    });
    renderApp("/fleet");
    expect(await screen.findByText(/No machine is trusted/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Trust a/a" }));
    const dialog = screen.getByRole("dialog", { name: "Trust a/a?" });
    expect(dialog).toHaveTextContent("It will be sent the rows of your data");
    expect(calls.some((c) => c.method === "PATCH")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Trust it" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ trusted: true }),
    );
  });

  it("drains without asking, and highlights the version that differs", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/hosts": [
        host("a", [machine("a")]),
        host("b", [machine("b")]),
        host("c", [machine("c", { version: "0.9", healthy: false })]),
      ],
      "PATCH /api/machines/m-a": machine("a"),
    });
    renderApp("/fleet");
    expect(await screen.findByText("! 0.9 (differs)")).toBeInTheDocument();
    expect(screen.getByText("✕ down")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Drain a/a" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ drained: true }),
    );
  });

  it("shows the cells and tokens of each machine", async () => {
    fakeApi({
      "GET /api/hosts": [host("a", [machine("a")]), host("b", [machine("b")])],
      "GET /api/machines/usage": [
        { machine_id: "m-a", cells: 1200, prompt_tokens: 34567, completion_tokens: 890 },
      ],
    });
    renderApp("/fleet");
    expect(await screen.findByText("34,567 / 890")).toBeInTheDocument();
    const [a, b] = screen.getAllByRole("row").slice(1);
    expect(a).toHaveTextContent("1,200");
    expect(within(b).getByText("0 / 0")).toBeInTheDocument();
  });

  it("adds a host, probes it and says when it does not answer", async () => {
    const user = userEvent.setup();
    const added = host("new", []);
    const calls = fakeApi({
      "GET /api/hosts": [],
      "POST /api/hosts": added,
      "POST /api/hosts/h-new/probe": { ok: false, error: "connection refused", host: added },
    });
    renderApp("/fleet");
    await screen.findByText("No hosts yet");
    await user.type(screen.getByRole("textbox", { name: "Host name" }), "new");
    await user.type(screen.getByRole("textbox", { name: "Address" }), "http://127.0.0.1:1");
    await user.click(screen.getByRole("button", { name: "Add and probe" }));
    expect(await screen.findByText(/did not answer: connection refused/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/api/hosts" && c.method === "POST")?.body).toEqual({
      name: "new",
      kind: "ollama",
      base_url: "http://127.0.0.1:1",
      max_concurrency: 1,
    });
  });

  it("finds the common version", () => {
    const run = (...versions: (string | null)[]) =>
      commonVersion(versions.map((version) => ({ version })) as Machine[]);
    expect(run("1.0", "1.0", null)).toBeNull();
    expect(run("0.9", "1.0", "0.9")).toBe("0.9");
    expect(run("0.9", "0.10")).toBe("0.10");
  });
});

describe("machine lanes", () => {
  it("shows the slots, rate and state of each machine working on the run", async () => {
    vi.stubGlobal("EventSource", FakeEventSource);
    fakeApi({
      // A whole summary: the grid and header above the lanes read it too.
      "GET /api/runs/r1": {
        id: "r1",
        project_id: "p1",
        project_name: "Fruit",
        number: 1,
        status: "running",
        wait_reason: null,
        counts: {
          total: 0,
          pending: 0,
          leased: 0,
          done: 0,
          skipped: 0,
          failed: 0,
          blocked: 0,
          cancelled: 0,
        },
        needs_review: 0,
        cut_off: [],
        rate_per_min: 0,
        eta_seconds: null,
        last_seq: 0,
        machines: [
          { id: "1", name: "alpha", state: "working", in_flight: 1, slots: 2, rate_per_min: 14 },
          { id: "2", name: "beta", state: "not_allowed", in_flight: 0, slots: 1, rate_per_min: 0 },
          // Between two cells: it answered for this run in the last minute.
          { id: "3", name: "gamma", state: "idle", in_flight: 0, slots: 1, rate_per_min: 9 },
          { id: "4", name: "delta", state: "idle", in_flight: 0, slots: 1, rate_per_min: 0 },
          { id: "5", name: "epsilon", state: "drained", in_flight: 1, slots: 1, rate_per_min: 3 },
          { id: "6", name: "zeta", state: "down", in_flight: 0, slots: 1, rate_per_min: 2 },
        ],
      },
    });
    renderApp("/runs/r1");
    const lanes = await screen.findByRole("list", { name: "Machine lanes" });
    const [alpha, gamma, epsilon, ...rest] = within(lanes).getAllByRole("listitem");
    expect(rest).toEqual([]);
    expect(alpha).toHaveTextContent("alpha14 /minworking");
    expect(within(alpha).getByRole("img", { name: "1 of 2 slots busy" })).toBeInTheDocument();
    expect(gamma).toHaveTextContent("gamma9 /minworking");
    expect(within(gamma).getByRole("img", { name: "0 of 1 slots busy" })).toBeInTheDocument();
    expect(epsilon).toHaveTextContent("epsilon3 /mindrained");
    expect(screen.getByRole("separator", { name: "Machines" })).toHaveAttribute(
      "aria-orientation",
      "horizontal",
    );

    // The stream's summary moves the lanes with the header: no lane says
    // "working" under a header that says finished.
    await waitFor(() => expect(FakeEventSource.all.length).toBeGreaterThan(0));
    const run = await (await fetch(new Request("http://localhost/api/runs/r1"))).json();
    act(() =>
      FakeEventSource.all.at(-1)?.emit("summary", {
        ...run,
        status: "finished",
        machines: [
          { id: "1", name: "alpha", state: "idle", in_flight: 0, slots: 2, rate_per_min: 0 },
        ],
      }),
    );
    expect(await screen.findByText(/No machine is working on this run/)).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Machine lanes" })).not.toBeInTheDocument();
  });
});
