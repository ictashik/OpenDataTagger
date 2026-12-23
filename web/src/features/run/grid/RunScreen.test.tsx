import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp } from "@/test/renderApp";
import { cell, fakeRun, type FakeRunOptions } from "../test/fakeRun";

const slow = { timeout: 5000 };

async function open(options?: FakeRunOptions, path = "/runs/r1") {
  const server = fakeRun(options);
  const user = userEvent.setup();
  const app = renderApp(path);
  const grid = await screen.findByRole("grid", { name: "Run rows" }, slow);
  await within(grid).findByText("item 1", undefined, slow);
  return { server, user, grid, ...app };
}

const header = () => screen.getByRole("banner");

describe("run grid", () => {
  it("test_i5_opening_and_filtering_a_run_only_reads", async () => {
    const { server, user } = await open();
    await user.click(screen.getByRole("button", { name: /^Failed/ }));
    await screen.findByText("No failed rows.");
    expect(server.posts()).toEqual([]);
  });

  it("shows input and output columns, each answer with its machine", async () => {
    const { grid } = await open();
    expect(await within(grid).findByRole("columnheader", { name: /is_fruit\s*·\s*yes\/no/ })).toBeVisible();
    expect(within(grid).getByRole("columnheader", { name: /size\s*·\s*2 options/ })).toBeVisible();
    const row = within(grid).getAllByRole("row")[1];
    expect(row).toHaveTextContent("item 1");
    expect(row).toHaveTextContent("yes box-a");
    expect(header()).toHaveTextContent("6 / 6 cells");
  });

  it("test_i1_a_failed_cell_says_failed_and_shows_no_value", async () => {
    const failed = cell(0, 0, { status: "failed", value: null, effective_value: null, tries: 3 });
    const { grid } = await open({ rows: 1, cells: [failed, cell(0, 1)] });
    expect(within(grid).getByRole("gridcell", { name: "failed 3 tries" })).toBeVisible();
    expect(within(header()).getByRole("link", { name: "1 failed" })).toBeInTheDocument();
  });

  it("test_i2_shows_the_data_and_columns_the_run_started_with", async () => {
    const { grid, server } = await open({ projectChanged: true });
    expect(await within(grid).findByRole("columnheader", { name: /is_fruit\s*·\s*yes\/no/ })).toBeVisible();
    expect(within(grid).getByRole("columnheader", { name: "name" })).toBeVisible();
    expect(within(grid).getByText("item 1")).toBeVisible();
    expect(grid).not.toHaveTextContent(/renamed_since|newer upload/);
    expect(server.sent.map((s) => s.path)).not.toContain("/api/projects/p1/rows");
  });

  it("starts the stream from the run's newest change and applies events", async () => {
    const cells = [cell(0, 0, { seq: 41, status: "leased", value: null, effective_value: null }), cell(0, 1, { seq: 40 })];
    // A change in a block that is not on screen: only the summary knows of it.
    const { server, grid } = await open({ rows: 1, cells, lastSeq: 57 });
    await waitFor(() => expect(server.stream()?.url).toBe("/api/runs/r1/events?since=57"));
    expect(within(grid).getByRole("gridcell", { name: "tagging box-a" })).toBeVisible();

    act(() => {
      server.stream().emit("cells", { seq: 58, cells: [cell(0, 0, { seq: 58, value: "no", effective_value: "no" })] });
    });
    expect(within(grid).getByRole("gridcell", { name: "no box-a" })).toBeVisible();
  });

  it("pauses from the header and follows the summary events", async () => {
    const { server, user } = await open();
    await user.click(within(header()).getByRole("button", { name: /Pause/ }));
    expect(await within(header()).findByRole("button", { name: "Resume" })).toBeInTheDocument();
    expect(server.posts().map((p) => p.path)).toEqual(["/api/runs/r1/pause"]);
    expect(header()).toHaveTextContent("paused");
  });

  it("lets the run controls wrap, so none is cut off out of reach", async () => {
    await open();
    const stop = within(header()).getByRole("button", { name: "Stop" });
    expect(stop.closest(".overflow-x-auto, .overflow-hidden")).toBeNull();
    expect(stop.closest(".flex-wrap")).not.toBeNull();
  });

  it("asks before stopping", async () => {
    const { server, user } = await open();
    await user.click(within(header()).getByRole("button", { name: "Stop" }));
    const dialog = screen.getByRole("dialog", { name: "Stop this run?" });
    expect(server.posts()).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: "Stop run" }));
    await waitFor(() => expect(server.posts().map((p) => p.path)).toEqual(["/api/runs/r1/stop"]));
  });

  it("says why a run is waiting", async () => {
    await open({ status: "waiting", wait_reason: "no machine serves tiny" });
    expect(screen.getByText(/no machine serves tiny/)).toBeVisible();
    expect(within(header()).getByRole("button", { name: "Retry now" })).toBeInTheDocument();
  });

  it("says which columns were cut off at the token limit and what to change", async () => {
    const error =
      "cut off at the token limit (8000 tokens, max_tokens 8000): raise max_tokens or lower thinking, then start a new run";
    const failed = cell(0, 0, { status: "failed", value: null, effective_value: null, error });
    const { user, grid } = await open({
      rows: 1,
      cells: [failed, cell(0, 1)],
      cutOff: [{ column: "is_fruit", cells: 1 }],
    });
    const notice = screen.getByText(/Cut off at the token limit/);
    expect(notice).toHaveTextContent("1 cell of is_fruit. Raise max_tokens or lower thinking");
    expect(within(notice).getByRole("link", { name: "Open columns" })).toHaveAttribute(
      "href",
      "/projects/p1/columns",
    );
    await user.click(within(grid).getByRole("gridcell", { name: /failed/ }));
    const inspector = screen.getByRole("complementary", { name: "Inspector" });
    expect(await within(inspector).findByText(`✕ ${error}`)).toBeVisible();
  });

  it("moves the selection with J K H L, and Space pauses only from the grid", async () => {
    const { server, user, grid } = await open();
    await within(grid).findByRole("columnheader", { name: /is_fruit/ });
    const selected = () => within(grid).queryByRole("gridcell", { selected: true });

    await user.keyboard(" ");
    expect(server.posts()).toEqual([]);
    await user.keyboard("j");
    expect(selected()?.id).toBe("cell-0-col-0");
    await user.keyboard("jl");
    expect(selected()?.id).toBe("cell-1-col-1");
    await user.keyboard("kh");
    expect(selected()?.id).toBe("cell-0-col-0");
    expect(grid).not.toHaveFocus();

    await user.click(selected()!);
    expect(grid).toHaveFocus();
    await user.keyboard(" ");
    await waitFor(() => expect(server.posts().map((p) => p.path)).toEqual(["/api/runs/r1/pause"]));
  });

  it("never takes keys from a text field", async () => {
    const { user, grid } = await open();
    const field = screen.getByLabelText("Go to row");
    await user.type(field, "jkl/");
    expect(within(grid).queryByRole("gridcell", { selected: true })).toBeNull();
    await user.clear(field);
    await user.type(field, "2{Enter}");
    expect(within(grid).getByRole("gridcell", { selected: true }).id).toBe("cell-1-col-0");
  });

  it("filters from the URL and goes to the filters with /", async () => {
    const cells = [cell(0, 0), cell(1, 0, { status: "failed", value: null, effective_value: null })];
    const server = fakeRun({ rows: 2, cells });
    const user = userEvent.setup();
    renderApp("/runs/r1?filter=failed");
    const grid = await screen.findByRole("grid", { name: "Run rows" }, slow);
    await within(grid).findByText("item 2", undefined, slow);
    expect(within(grid).queryByText("item 1")).toBeNull();
    expect(server.sent.some((s) => s.query.get("filter") === "failed")).toBe(true);
    await user.keyboard("/");
    expect(screen.getByRole("button", { name: /^Failed/ })).toHaveFocus();
  });

  it("offers the exports as downloads", async () => {
    const { user } = await open();
    await user.click(within(header()).getByRole("button", { name: "Export" }));
    // What the server adds, and no more (DESIGN §12).
    expect(
      screen.getByRole("checkbox", { name: "Include the machine and model of each answer" }),
    ).not.toBeChecked();
    expect(screen.getByRole("link", { name: "CSV" })).toHaveAttribute(
      "href",
      "/api/runs/r1/export?format=csv&provenance=0",
    );
  });
});
