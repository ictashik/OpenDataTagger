import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp } from "@/test/renderApp";
import { cell, fakeRun, type FakeRunOptions } from "../test/fakeRun";

const slow = { timeout: 5000 };

async function open(options?: FakeRunOptions, path = "/runs/r1") {
  const server = fakeRun(options);
  const user = userEvent.setup();
  renderApp(path);
  const grid = await screen.findByRole("grid", { name: "Run rows" }, slow);
  await within(grid).findByText("item 1", undefined, slow);
  return { server, user, grid };
}

const trackButton = () => screen.getByRole("button", { name: "Track" });
const leased = (row: number, seq: number) =>
  cell(row, 0, { status: "leased", value: null, effective_value: null, elapsed_ms: null, seq });

/** 600 px of mocked grid, the header off, and the work 6/10 of the way down. */
const topFor = (row: number) => row * 28 - (600 - 28) * 0.6;

describe("tracking the work", () => {
  it("is offered only while the run is going", async () => {
    await open({ status: "paused" });
    expect(screen.queryByRole("button", { name: "Track" })).toBeNull();
  });

  it("goes down to the cells in flight and stays with them, asking for nothing new", async () => {
    const { server, user, grid } = await open({ rows: 500 });
    const emit = (row: number, seq: number) =>
      act(() => server.stream().emit("cells", { seq, cells: [leased(row, seq)] }));
    await waitFor(() => expect(server.stream()).toBeDefined());
    emit(200, 200);
    expect(grid.scrollTop).toBe(0); // nothing moves until asked

    await user.click(trackButton());
    expect(trackButton()).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => expect(grid.scrollTop).toBeCloseTo(topFor(200), 0), slow);
    fireEvent.scroll(grid);
    await within(grid).findByText("item 201", undefined, slow);
    const asked = server.sent.length;

    // The answer comes and the next call starts a row on.
    act(() =>
      server.stream().emit("cells", { seq: 202, cells: [cell(200, 0, { seq: 201 }), leased(201, 202)] }),
    );
    await waitFor(() => expect(grid.scrollTop).toBeCloseTo(topFor(201), 0), slow);
    fireEvent.scroll(grid);
    expect(trackButton()).toHaveAttribute("aria-pressed", "true");
    expect(server.sent.length).toBe(asked);
    expect(server.posts()).toEqual([]);
  });

  it("starts where the counts put the work when no cell of it has been seen", async () => {
    const cells = Array.from({ length: 500 }, (_, row) =>
      row < 300
        ? [cell(row, 0), cell(row, 1)]
        : [0, 1].map((c) => cell(row, c, { status: "pending", value: null, effective_value: null })),
    ).flat();
    const { user, grid } = await open({ rows: 500, cells });
    await user.click(trackButton());
    await waitFor(() => expect(grid.scrollTop).toBeCloseTo(topFor(300), 0), slow);
  });

  it.each([
    ["the wheel", async (grid: HTMLElement) => void fireEvent.wheel(grid, { deltaY: -50 })],
    ["a pointer on the grid", async (grid: HTMLElement) => void fireEvent.pointerDown(grid)],
    [
      "the scroll bar",
      async (grid: HTMLElement) => {
        grid.scrollTop = 90;
        fireEvent.scroll(grid);
      },
    ],
    ["J", async () => await userEvent.keyboard("j")],
    [
      "Page Down in the grid",
      async (grid: HTMLElement) => {
        grid.focus();
        await userEvent.keyboard("{PageDown}");
      },
    ],
  ])("lets go for %s", async (_, takeOver) => {
    const { user, grid } = await open({ rows: 40 });
    await user.click(trackButton());
    expect(trackButton()).toHaveAttribute("aria-pressed", "true");
    await takeOver(grid);
    await waitFor(() => expect(trackButton()).toHaveAttribute("aria-pressed", "false"));
  });

  it("shows all the rows to track in, and lets go when others are chosen", async () => {
    fakeRun(); // no row is flagged: there is no grid yet
    const user = userEvent.setup();
    renderApp("/runs/r1?filter=flagged");
    await screen.findByText("No flagged rows.", undefined, slow);
    await user.click(await screen.findByRole("button", { name: "Track" }, slow));
    expect(screen.getByRole("button", { name: "All" })).toHaveAttribute("aria-pressed", "true");
    expect(trackButton()).toHaveAttribute("aria-pressed", "true");
    await user.click(screen.getByRole("button", { name: /^Failed/ }));
    expect(trackButton()).toHaveAttribute("aria-pressed", "false");
  });

  it("crosses a cell being tagged in the time the last call took", async () => {
    const { server, grid } = await open();
    await waitFor(() => expect(server.stream()).toBeDefined());
    act(() =>
      server.stream().emit("cells", { seq: 101, cells: [cell(0, 0, { seq: 101, elapsed_ms: 3_400 })] }),
    );
    const answered = within(grid).getAllByRole("gridcell", { name: "yes box-a" })[0];
    expect(answered.querySelector("[data-light=answered]")).not.toBeNull();
    act(() => server.stream().emit("cells", { seq: 102, cells: [leased(1, 102)] }));
    const working = within(grid).getByRole("gridcell", { name: "tagging box-a" });
    const light = working.querySelector<HTMLElement>("[data-light=crossing]")!;
    expect(light.style.getPropertyValue("--light-time")).toBe("3400ms");
    expect(screen.getByText("last call 3.4 s")).toBeVisible();
  });
});
