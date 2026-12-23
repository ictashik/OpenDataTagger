import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fakeApi, host, machine, project, type Call } from "@/features/projects/fakeApi";
import { renderApp } from "@/test/renderApp";
import {
  closedInWords,
  fieldValue,
  fromDraft,
  problemOf,
  startAfter,
  toDraft,
  tonight,
  windowInWords,
} from "./hours";

const NOW = "2026-01-05T17:05:00+01:00";
const found = (fields: Record<string, unknown> = {}) => ({
  now: NOW,
  machines: [{ machine_id: "m-a", hours: null, closed: null, ...fields }],
});

describe("hours on Fleet", () => {
  it("says when a machine is closed, and until when", async () => {
    fakeApi({
      "GET /api/hosts": [host("a", [machine("a")])],
      "GET /api/schedule": found({
        hours: [{ days: [0, 1, 2, 3, 4], from: "22:00", to: "07:00" }],
        closed: "outside its hours until 2026-01-05T22:00+01:00",
      }),
    });
    renderApp("/fleet");
    expect(await screen.findByText("Mon–Fri 22:00–07:00")).toBeInTheDocument();
    expect(screen.getByText("closed until 22:00")).toBeInTheDocument();
  });

  it("sets hours, saying whose clock they are", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/hosts": [host("a", [machine("a")])],
      "GET /api/schedule": found(),
      "PATCH /api/machines/m-a": machine("a"),
    });
    renderApp("/fleet");
    expect(await screen.findByText("any time")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Hours of a/a" }));
    const dialog = screen.getByRole("dialog", { name: "Hours of a/a" });
    expect(dialog).toHaveTextContent("The server’s clock read 17:05 (UTC+01:00).");
    await user.click(within(dialog).getByRole("radio", { name: "Only in these hours" }));
    await user.click(within(dialog).getByRole("checkbox", { name: "Sat" }));
    await user.click(within(dialog).getByRole("checkbox", { name: "Sun" }));
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({
        hours: [{ days: [0, 1, 2, 3, 4], from: "22:00", to: "07:00" }],
      }),
    );
    // The schedule is asked again, so the table shows what was saved.
    await waitFor(() =>
      expect(calls.filter((c) => c.path === "/api/schedule").length).toBeGreaterThan(1),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("clears them, and keeps the dialog open when the server refuses", async () => {
    const user = userEvent.setup();
    let refuse = true;
    const calls = fakeApi({
      "GET /api/hosts": [host("a", [machine("a")])],
      "GET /api/schedule": found({ hours: [{ days: null, from: "00:00", to: "24:00" }] }),
      "PATCH /api/machines/m-a": () =>
        refuse ? Response.json({ detail: "not now" }, { status: 422 }) : machine("a"),
    });
    renderApp("/fleet");
    await user.click(await screen.findByRole("button", { name: "Hours of a/a" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("radio", { name: "At any time" }));
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByText(/not now/)).toBeInTheDocument();
    refuse = false;
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.filter((c) => c.method === "PATCH").at(-1)?.body).toEqual({ hours: null });
  });
});

describe("starting a run later", () => {
  const preview = (call: Call) => {
    const body = call.body as { models: string[]; start_after?: string };
    return {
      project_id: "p1",
      dataset_id: "d1",
      columns: ["mood"],
      rows: 3,
      cells: 3,
      models: body.models,
      sample_rows: null,
      priority: 0,
      machines: [
        { machine_id: "m-a", host_name: "a", name: "a", allowed: true, reason: null, label: "a/a" },
      ],
      unprobed_hosts: [],
      wait_reason: body.start_after ? `scheduled to start at ${body.start_after}` : null,
      needs: [],
    };
  };

  it("sends the time as an instant, and refuses one that has passed", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 1 },
      "GET /api/projects/p1/runs": [],
      "GET /api/hosts": [host("a", [machine("a")])],
      "POST /api/projects/p1/runs/preview": preview,
      "POST /api/projects/p1/runs": { id: "r9" },
    });
    const { router } = renderApp("/projects/p1/runs");
    await user.click(await screen.findByRole("button", { name: "Start a run…" }));
    const field = await screen.findByLabelText("Start time");
    await user.click(screen.getByRole("radio", { name: "Later, at" }));
    expect((field as HTMLInputElement).value).toMatch(/T22:00$/);

    await user.clear(field);
    await user.type(field, "2001-01-01T10:00");
    expect(screen.getByRole("alert")).toHaveTextContent("That time has passed.");
    expect(screen.getByRole("button", { name: "Schedule it" })).toBeDisabled();

    const later = fieldValue(new Date(Date.now() + 86_400_000));
    await user.clear(field);
    await user.type(field, later);
    const start_after = new Date(later).toISOString();
    const note = await screen.findByText(/scheduled to start at/);
    expect(within(note).queryByRole("link")).not.toBeInTheDocument(); // nothing to do on Fleet
    await user.click(screen.getByRole("button", { name: "Schedule it" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/runs/r9"));
    const sent = calls.find((c) => c.path === "/api/projects/p1/runs" && c.method === "POST");
    expect(sent?.body).toEqual({
      models: ["tiny:1b"],
      sample_rows: null,
      priority: 0,
      start_after,
    });
  });
});

describe("hours and times", () => {
  it("turns a window into what the form holds and back", () => {
    const whole = { days: null, from: "00:00", to: "24:00" };
    expect(toDraft(whole)).toEqual({ from: "00:00", to: "00:00", days: [0, 1, 2, 3, 4, 5, 6] });
    expect(fromDraft(toDraft(whole))).toEqual(whole);
    expect(fromDraft({ from: "22:00", to: "00:00", days: [6, 4] })).toEqual({
      days: [4, 6],
      from: "22:00",
      to: "24:00",
    });
  });

  it("finds what the server would refuse", () => {
    const days = [0];
    expect(problemOf({ from: "", to: "07:00", days })).toBe("Give both times.");
    expect(problemOf({ from: "07:00", to: "07:00", days })).toMatch(/same time/);
    expect(problemOf({ from: "07:00", to: "08:00", days: [] })).toBe("Tick at least one day.");
    expect(problemOf({ from: "00:00", to: "00:00", days })).toBeNull();
  });

  it("writes days as spans, and a closing with its date only on another day", () => {
    expect(windowInWords({ days: [0, 1, 2, 4, 5], from: "01:00", to: "02:00" })).toBe(
      "Mon–Wed, Fri, Sat 01:00–02:00",
    );
    expect(closedInWords("outside its hours until 2026-01-06T22:00+01:00", NOW)).toBe(
      "closed until 2026-01-06 22:00",
    );
    expect(closedInWords("its hours cannot be read; set them again", NOW)).toBe(
      "its hours cannot be read; set them again",
    );
  });

  it("offers the next 22:00, on this computer's clock", () => {
    expect(tonight(new Date(2026, 0, 5, 12))).toBe("2026-01-05T22:00");
    expect(tonight(new Date(2026, 0, 5, 22))).toBe("2026-01-06T22:00");
    expect(startAfter(null)).toEqual({ start: null, problem: null });
    expect(startAfter("").problem).toBe("Give a date and time.");
  });
});
