import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { fakeApi } from "@/features/projects/fakeApi";
import { renderApp } from "@/test/renderApp";
import { newsOf, type Seen, type StatusRun } from "./news";

function run(over: Partial<StatusRun> = {}): StatusRun {
  return {
    id: "r1",
    project_id: "p1",
    project_name: "Fruit",
    number: 3,
    status: "running",
    wait_reason: null,
    counts: { total: 10, pending: 0, leased: 0, done: 8, skipped: 0, failed: 2, blocked: 0, cancelled: 0 },
    needs_review: 0,
    rate_per_min: 0,
    eta_seconds: null,
    finished_at: null,
    machines_working: 0,
    attention: false,
    ...over,
  };
}

const since = Date.parse("2026-01-02T00:00:00+00:00");
const seen: Seen = new Map([["r1", "running"]]);

describe("newsOf", () => {
  it("tells of a run that finished, failed, waits or was paused by the engine", () => {
    expect(newsOf(seen, [run({ status: "finished_with_errors" })], since)).toEqual([
      { runId: "r1", title: "Fruit: run 3 finished with errors", body: "8 of 10 cells answered, 2 failed" },
    ]);
    expect(newsOf(seen, [run({ status: "waiting", wait_reason: "no machine" })], since)).toEqual([
      { runId: "r1", title: "Fruit: run 3 is waiting", body: "no machine" },
    ]);
    expect(newsOf(seen, [run({ status: "paused", wait_reason: "rejected" })], since)).toHaveLength(1);
  });

  it("says nothing of what a person did, or of what has not changed", () => {
    for (const status of ["running", "paused", "stopped"] as const)
      expect(newsOf(seen, [run({ status })], since)).toEqual([]);
    expect(newsOf(new Map([["r1", "finished"]]), [run({ status: "finished" })], since)).toEqual([]);
  });

  it("tells of a new run that finished since, not of an old one coming back into view", () => {
    const finished = (finished_at: string) => run({ id: "r2", status: "finished", finished_at });
    expect(newsOf(seen, [finished("2026-01-02T00:01:00+00:00")], since)).toHaveLength(1);
    expect(newsOf(seen, [finished("2026-01-01T00:00:00+00:00")], since)).toEqual([]);
  });
});

function fakeNotification(permission: NotificationPermission, answer: NotificationPermission) {
  const shown: { title: string; options?: NotificationOptions }[] = [];
  class Fake {
    static permission = permission;
    static requestPermission = vi.fn(async () => (Fake.permission = answer));
    onclick: (() => void) | null = null;
    constructor(title: string, options?: NotificationOptions) {
      shown.push({ title, options });
    }
    close() {}
  }
  vi.stubGlobal("Notification", Fake);
  return { shown, Fake };
}

const button = () => screen.findByRole("button", { name: "Notify me about runs" });

describe("notify button", () => {
  it("asks the browser, then notifies when a run finishes", async () => {
    const { shown, Fake } = fakeNotification("default", "granted");
    const status = { engine_running: true, runs: [run()] };
    const calls = fakeApi({ "GET /api/status": status, "GET /api/hosts": [] });
    const user = userEvent.setup();
    const { queryClient } = renderApp("/fleet");

    expect(await button()).toHaveAttribute("aria-pressed", "false");
    expect(calls.some((c) => c.path === "/api/status")).toBe(false);
    await user.click(await button());
    expect(Fake.requestPermission).toHaveBeenCalled();
    await waitFor(() => expect(calls.some((c) => c.path === "/api/status")).toBe(true));
    await waitFor(() => expect(queryClient.isFetching()).toBe(0));
    expect(shown).toEqual([]);

    status.runs = [run({ status: "finished", counts: { ...run().counts, done: 10, failed: 0 } })];
    await act(() => queryClient.refetchQueries({ queryKey: ["notify", "status"] }));
    await waitFor(() =>
      expect(shown).toEqual([
        { title: "Fruit: run 3 finished", options: { body: "10 of 10 cells answered", tag: "r1" } },
      ]),
    );
    expect(await button()).toHaveAttribute("aria-pressed", "true");
    expect(window.localStorage.getItem("odt.notify")).toBe("on");
  });

  it("says why when the browser refuses", async () => {
    fakeNotification("default", "denied");
    fakeApi({ "GET /api/hosts": [] });
    const user = userEvent.setup();
    renderApp("/fleet");
    await user.click(await button());
    expect(await screen.findByRole("dialog", { name: "Notifications are blocked" })).toBeVisible();
    expect(window.localStorage.getItem("odt.notify")).toBeNull();
  });

  it("is not offered where the browser has no notifications", async () => {
    fakeApi({ "GET /api/hosts": [] });
    renderApp("/fleet");
    await screen.findByRole("group", { name: "Theme" });
    expect(screen.queryByRole("button", { name: "Notify me about runs" })).toBeNull();
  });
});
