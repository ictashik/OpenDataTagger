/** Choosing the columns of a run (issue #91). Synthetic data only. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp } from "@/test/renderApp";
import { column, fakeApi, host, machine, project, type Call } from "./fakeApi";

const columns = [column("c1", "topic"), column("c2", "tone"), column("c3", "summary")];

interface Asked {
  column_ids?: string[];
  models: string[];
}

/** As the server answers when `summary` sees `topic`, and nothing else is seen. */
function preview(call: Call) {
  const asked = (call.body as Asked).column_ids ?? ["c1", "c2", "c3"];
  const added =
    asked.includes("c3") && !asked.includes("c1")
      ? [{ column_id: "c1", column: "topic", needed_by: ["summary"] }]
      : [];
  const count = asked.length + added.length;
  return {
    project_id: "p1",
    dataset_id: "d1",
    columns: [],
    rows: 3,
    cells: 3 * count,
    models: ["tiny:1b"],
    sample_rows: null,
    priority: 0,
    machines: [],
    unprobed_hosts: [],
    wait_reason: null,
    needs: [],
    added,
  };
}

async function open(list = columns) {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET /api/projects/p1": { ...project, column_count: list.length },
    "GET /api/projects/p1/runs": [],
    "GET /api/projects/p1/columns": list,
    "GET /api/hosts": [host("local", [machine("local")])],
    "POST /api/projects/p1/runs/preview": preview,
    "POST /api/projects/p1/runs": { id: "r1" },
  });
  renderApp("/projects/p1/runs");
  await user.click(await screen.findByRole("button", { name: "Start a run…" }));
  const dialog = await screen.findByRole("dialog", { name: "Start a run" });
  const started = () =>
    calls.filter((c) => c.method === "POST" && c.path === "/api/projects/p1/runs");
  const start = () => within(dialog).getByRole("button", { name: "Start the run" });
  return { user, dialog, started, start };
}

const box = (dialog: HTMLElement, name: RegExp) =>
  within(dialog).getByRole("checkbox", { name });

describe("choosing the columns of a run", () => {
  it("takes every column unless one is unticked, and then sends no list", async () => {
    const { user, dialog, started, start } = await open();
    expect(await within(dialog).findByText("9 cells")).toBeInTheDocument();
    for (const name of [/^topic/, /^tone/, /^summary/]) expect(box(dialog, name)).toBeChecked();
    await user.click(box(dialog, /^tone/));
    await user.click(box(dialog, /^tone/));
    await waitFor(() => expect(start()).toBeEnabled());
    await user.click(start());
    await waitFor(() => expect(started()).toHaveLength(1));
    expect(started()[0]?.body).not.toHaveProperty("column_ids");
  });

  it("shows what is added to the choice, and starts with what was picked", async () => {
    const { user, dialog, started, start } = await open();
    await within(dialog).findByText("9 cells");
    await user.click(box(dialog, /^topic/));
    expect(await within(dialog).findByText("added: needed by summary")).toBeInTheDocument();
    expect(box(dialog, /^topic/)).toBeChecked();
    expect(box(dialog, /^topic/)).toHaveAttribute("aria-disabled", "true");
    await user.click(box(dialog, /^topic/));
    expect(box(dialog, /^topic/)).toBeChecked();

    // Without the column that needs it, it is left out after all.
    await user.click(box(dialog, /^summary/));
    await waitFor(() => expect(box(dialog, /^topic/)).not.toBeChecked());
    expect(await within(dialog).findByText("3 cells")).toBeInTheDocument();
    await waitFor(() => expect(start()).toBeEnabled());
    await user.click(start());
    await waitFor(() => expect(started()).toHaveLength(1));
    expect(started()[0]?.body).toMatchObject({ column_ids: ["c2"], models: ["tiny:1b"] });
  });

  it("sends the picked columns and the random sample together", async () => {
    const { user, dialog, started } = await open();
    await within(dialog).findByText("9 cells");
    await user.click(box(dialog, /^tone/));
    await user.click(within(dialog).getByRole("radio", { name: /A sample of/ }));
    await user.click(within(dialog).getByRole("radio", { name: "Rows picked at random" }));
    await user.type(within(dialog).getByRole("textbox", { name: /Seed/ }), "5");
    const start = within(dialog).getByRole("button", { name: "Run the sample" });
    await waitFor(() => expect(start).toBeEnabled());
    await user.click(start);
    await waitFor(() => expect(started()).toHaveLength(1));
    expect(started()[0]?.body).toMatchObject({
      column_ids: ["c1", "c3"],
      sample_rows: 10,
      sample_mode: "random",
      sample_seed: 5,
    });
  });

  it("starts nothing with no column", async () => {
    const { user, dialog, start } = await open();
    await within(dialog).findByText("9 cells");
    for (const name of [/^topic/, /^tone/, /^summary/]) await user.click(box(dialog, name));
    expect(within(dialog).getByText("Choose at least one column.")).toBeInTheDocument();
    expect(start()).toBeDisabled();
  });

  it("asks nothing about columns when there is only one", async () => {
    const { dialog } = await open([column("c1", "topic")]);
    await within(dialog).findByRole("region", { name: "Machines" });
    expect(within(dialog).queryByRole("group", { name: "Columns" })).not.toBeInTheDocument();
  });
});
