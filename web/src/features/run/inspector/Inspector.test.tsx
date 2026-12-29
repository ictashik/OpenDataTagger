import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp } from "@/test/renderApp";
import { cell, fakeRun, type FakeRunOptions } from "../test/fakeRun";
import { editorFor } from "./editor";

const slow = { timeout: 5000 };

async function open(options?: FakeRunOptions) {
  const server = fakeRun(options);
  const user = userEvent.setup();
  renderApp("/runs/r1");
  const grid = await screen.findByRole("grid", { name: "Run rows" }, slow);
  await within(grid).findByRole("columnheader", { name: /is_fruit/ }, slow);
  const panel = screen.queryByRole("group", { name: "Selected cell" })!;
  return { server, user, grid, panel };
}

const posted = (server: ReturnType<typeof fakeRun>) =>
  server.posts().map((p) => [p.path, p.body]);

describe("inspector", () => {
  it("asks for a cell when none is selected", async () => {
    const { panel, server, user } = await open();
    expect(panel).toHaveTextContent("No cell selected");
    await user.keyboard("aexr");
    expect(server.posts()).toEqual([]);
  });

  it("collapses, and a click on a tagged cell opens it again", async () => {
    const cells = [
      cell(0, 0),
      cell(0, 1, { status: "pending", value: null, effective_value: null }),
    ];
    const { panel, user, grid, server } = await open({ rows: 1, cells });
    const answer = (column: number) =>
      within(grid).getAllByRole("gridcell").filter((c) => c.hasAttribute("aria-selected"))[column];
    await within(grid).findByText("yes", undefined, slow);
    await user.click(screen.getByRole("button", { name: "Hide inspector" }));
    expect(panel).not.toBeVisible();
    expect(screen.queryByRole("separator", { name: "Run inspector" })).not.toBeInTheDocument();
    expect(window.localStorage.getItem("odt.inspector-open")).toBe("0");
    const hints = screen.getByRole("contentinfo", { name: "Keyboard shortcuts" });
    expect(hints).toHaveTextContent("inspect");
    await waitFor(() => expect(hints).not.toHaveTextContent("accept"));

    // A queued cell has nothing to show, and moving by key does not ask to.
    await user.click(answer(1));
    expect(panel).not.toBeVisible();
    await user.keyboard("h");
    expect(answer(0)).toHaveAttribute("aria-selected", "true");
    expect(panel).not.toBeVisible();
    // Nor do the hidden controls act.
    await user.keyboard("axr");
    expect(server.posts()).toEqual([]);

    await user.click(answer(0));
    expect(panel).toBeVisible();
    expect(await within(panel).findByText("Because.")).toBeVisible();
  });

  it("opens a collapsed inspector with Enter, and remembers it was collapsed", async () => {
    window.localStorage.setItem("odt.inspector-open", "0");
    const { user } = await open();
    expect(screen.queryByRole("group", { name: "Selected cell" })).not.toBeInTheDocument();
    await user.keyboard("j{Enter}");
    expect(screen.getByRole("group", { name: "Selected cell" })).toHaveFocus();
  });

  it("test_i3_the_inspector_shows_machine_model_tokens_and_time", async () => {
    const { panel, user } = await open();
    await user.keyboard("j");
    expect(await within(panel).findByText("Because.")).toBeVisible();
    expect(panel).toHaveTextContent("Row 1 · is_fruit");
    expect(panel).toHaveTextContent("item 1");
    for (const text of ["box-a", "tiny", "12 in · 3 out", "900 ms"])
      expect(within(panel).getAllByText(text, { exact: false }).length).toBeGreaterThan(0);
    await user.click(await within(panel).findByText("Attempts (1)"));
    await user.click(within(panel).getByText("Exact prompt"));
    expect(within(panel).getByText("About item 1")).toBeVisible();
  });

  it("shows an attempt's thinking closed, with its characters and no token count of its own", async () => {
    const text = "synthetic reasoning";
    const { panel, user } = await open({ thinking: { text, chars: text.length } });
    await user.keyboard("j");
    await user.click(await within(panel).findByText("Attempts (1)"));
    const summary = within(panel).getByText(/^Thinking/, { selector: "summary" });
    expect(summary).toHaveTextContent(
      "Thinking · 19 characters · part of 3 output tokens, not counted apart",
    );
    expect(within(panel).getByText(text)).not.toBeVisible();
    await user.click(summary);
    expect(within(panel).getByText(text)).toBeVisible();
  });

  it("says how much of a cut thinking text it holds", async () => {
    const { panel, user } = await open({ thinking: { text: "cut \u{1F600}", chars: 20000 } });
    await user.keyboard("j");
    await user.click(await within(panel).findByText("Attempts (1)"));
    expect(within(panel).getByText(/^Thinking/, { selector: "summary" })).toHaveTextContent(
      "first 5 of 20,000 characters",
    );
  });

  it("shows nothing about thinking when an attempt has none", async () => {
    const { panel, user } = await open();
    await user.keyboard("j");
    await user.click(await within(panel).findByText("Attempts (1)"));
    expect(within(panel).queryByText(/Thinking/)).toBeNull();
  });

  it("test_i2_shows_the_row_and_column_the_run_started_with", async () => {
    const { panel, user, server } = await open({ projectChanged: true });
    await user.keyboard("j");
    expect(await within(panel).findByText("Because.")).toBeVisible();
    await waitFor(() => expect(panel).toHaveTextContent("item 1"));
    expect(panel).toHaveTextContent("Row 1 · is_fruit");
    // The column was a yes/no when the run started, so editing offers that.
    await user.keyboard("e");
    expect(await within(panel).findByRole("radio", { name: /yes/i })).toBeInTheDocument();
    expect(server.sent.map((s) => s.path)).not.toContain("/api/projects/p1/columns");
  });

  it("accepts with A and rejects with X", async () => {
    const { server, user, panel } = await open();
    await user.keyboard("j");
    await within(panel).findByRole("button", { name: /Accept/ });
    await user.keyboard("a");
    expect(await within(panel).findByText("Accepted by a person.")).toBeVisible();
    await user.keyboard("x");
    expect(await within(panel).findByText("Rejected: it is left empty.")).toBeVisible();
    expect(panel).toHaveTextContent("The model answered: yes");
    expect(posted(server)).toEqual([
      ["/api/cells/1/review", { action: "accept" }],
      ["/api/cells/1/review", { action: "reject" }],
    ]);
  });

  it("edits with E, offering only what the run's column allows", async () => {
    const { server, user, panel, grid } = await open();
    await user.keyboard("jl");
    await within(panel).findByText("Attempts (1)");
    await user.keyboard("e");
    const form = await within(panel).findByRole("form", { name: "Edit the answer" });
    const choices = within(form).getAllByRole("radio");
    expect(choices.map((c) => (c as HTMLInputElement).value)).toEqual(["low", "high"]);
    expect(choices[0]).toHaveFocus();
    // Keys typed into a control are not shortcuts.
    await user.keyboard("x");
    expect(server.posts()).toEqual([]);
    await user.click(within(form).getByRole("radio", { name: "high" }));
    await user.keyboard("{Enter}");
    expect(await within(panel).findByText("Edited by a person.")).toBeVisible();
    expect(posted(server)).toEqual([["/api/cells/2/review", { action: "edit", value: "high" }]]);
    expect(within(grid).getByRole("gridcell", { name: /high.*edited/ })).toBeVisible();
  });

  it("closes the editor with Escape, and Escape again goes back to the grid", async () => {
    const { user, panel, grid, server } = await open();
    await user.keyboard("j");
    await within(panel).findByText("Attempts (1)");
    await user.keyboard("{Enter}");
    expect(panel).toHaveFocus();
    await user.keyboard("e");
    await within(panel).findByRole("form", { name: "Edit the answer" });
    await user.keyboard("{Escape}");
    expect(within(panel).queryByRole("form")).toBeNull();
    panel.focus();
    await user.keyboard("{Escape}");
    expect(grid).toHaveFocus();
    expect(server.posts()).toEqual([]);
  });

  it("asks before a re-run removes a person's review", async () => {
    const cells = [cell(0, 0, { review: { action: "edit", value: "no" }, effective_value: "no" })];
    const { server, user, panel } = await open({ rows: 1, cells: [...cells, cell(0, 1)] });
    await user.keyboard("j");
    await within(panel).findByRole("button", { name: /Re-run/ });
    await user.keyboard("r");
    const dialog = await screen.findByRole("dialog", { name: "Run this cell again?" });
    expect(server.posts()).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: "Re-run" }));
    await waitFor(() => expect(posted(server)).toEqual([["/api/cells/1/rerun", undefined]]));
    expect(await within(panel).findByText(/Queued\./)).toBeVisible();
  });

  it("test_i1_a_failed_cell_has_no_value_and_can_be_answered_or_re_run", async () => {
    const failed = cell(0, 0, { status: "failed", value: null, effective_value: null, error: "timed out" });
    const { user, panel } = await open({ rows: 1, cells: [failed, cell(0, 1)] });
    await user.keyboard("j");
    expect(await within(panel).findByTestId("cell-value")).toHaveTextContent("failed");
    expect(panel).toHaveTextContent("timed out");
    expect(within(panel).queryByRole("button", { name: /Accept/ })).toBeNull();
    expect(within(panel).getByRole("button", { name: /Edit/ })).toBeVisible();
    expect(within(panel).getByRole("button", { name: /Re-run/ })).toBeVisible();
  });
});

describe("editorFor", () => {
  const schema = (answer: unknown) => ({ properties: { answer } });
  it("follows the frozen answer schema", () => {
    expect(editorFor(schema({ type: "string", enum: ["a"] }), undefined)).toEqual({
      kind: "choice",
      options: ["a"],
    });
    expect(editorFor(schema({ type: "number" }), undefined).kind).toBe("number");
    expect(editorFor(schema({ type: "string" }), undefined).kind).toBe("text");
    expect(editorFor(schema({ type: "object" }), undefined).kind).toBe("json");
  });
});
