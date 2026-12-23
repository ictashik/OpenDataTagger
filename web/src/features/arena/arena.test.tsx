import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fakeTrust, type Options } from "@/features/gold/fakeTrust";
import { renderApp } from "@/test/renderApp";

const slow = { timeout: 5000 };
const ARENAS = "/api/projects/p1/arenas";

async function start(options?: Options) {
  const server = fakeTrust(options);
  const user = userEvent.setup();
  const app = renderApp("/projects/p1/arena");
  const form = await screen.findByRole("form", { name: "New comparison" }, slow);
  return { ...app, server, user, form };
}

describe("arena", () => {
  it("labels five rows, runs two contenders and uses the winner", async () => {
    const server = fakeTrust();
    const user = userEvent.setup();
    const { router } = renderApp("/projects/p1/gold");
    for (const [index, key] of [..."yyyyn"].entries()) {
      await screen.findByRole("region", { name: `Row ${index + 1}` }, slow);
      await user.keyboard(key);
    }
    await screen.findByRole("region", { name: "Row 6" }, slow);

    await user.click(screen.getByRole("link", { name: "Compare models" }));
    const form = await screen.findByRole("form", { name: "New comparison" }, slow);
    expect(within(form).getByRole("radio", { name: "All 5 labelled rows" })).toBeChecked();
    await user.click(within(form).getByRole("button", { name: "Start the comparison" }));
    const table = await screen.findByRole("table", { name: "Contenders" }, slow);
    expect(server.posts(ARENAS)).toEqual([
      {
        column_id: "c1",
        contenders: [{ models: ["blunt:1b"] }, { models: ["sharp:7b"] }],
        rows: null,
      },
    ]);
    const [, best, second] = within(table).getAllByRole("row");
    expect(best).toHaveTextContent("best score");
    expect(best).toHaveTextContent("80.0%");
    expect(second).toHaveTextContent("20.0%");

    await user.click(within(best!).getByRole("button", { name: "Use this model" }));
    const dialog = await screen.findByRole("dialog");
    // The fake's first answer is "yes", right on four of five; it belongs to blunt:1b.
    expect(await within(dialog).findByRole("checkbox", { name: "blunt:1b" }, slow)).toBeChecked();
    expect(within(dialog).getByRole("checkbox", { name: "sharp:7b" })).not.toBeChecked();
    await user.click(within(dialog).getByRole("button", { name: "Start the run" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/runs/r9"), slow);
    expect(server.posts("/api/projects/p1/runs")).toEqual([
      { models: ["blunt:1b"], sample_rows: null, priority: 0 },
    ]);
  });

  it("without gold asks how many rows to compare and scores nothing", async () => {
    const { server, user, form } = await start();
    expect(form).toHaveTextContent("nothing is scored");
    const rows = within(form).getByRole("spinbutton", { name: "Rows to compare" });
    await user.clear(rows);
    expect(within(form).getByRole("button", { name: "Start the comparison" })).toBeDisabled();
    await user.type(rows, "3");
    await user.click(within(form).getByRole("button", { name: "Start the comparison" }));
    const table = await screen.findByRole("table", { name: "Contenders" }, slow);
    expect(server.posts(ARENAS)).toMatchObject([{ rows: 3 }]);
    expect(table).not.toHaveTextContent("%");
    expect(screen.getByText(/No row here is labelled/)).toBeVisible();
    expect(screen.queryByRole("region", { name: "Confusion" })).not.toBeInTheDocument();
  });

  it("marks agent gold and keeps it apart from accuracy", async () => {
    const { user, form } = await start({
      labels: [
        { row: 0, value: "yes", source: "human" },
        { row: 1, value: "no", source: "agent" },
      ],
    });
    expect(form).toHaveTextContent("1 agent label. Agreement with an agent is not accuracy");
    await user.click(within(form).getByRole("button", { name: "Start the comparison" }));
    const table = await screen.findByRole("table", { name: "Contenders" }, slow);
    expect(
      within(table).getByRole("columnheader", { name: "Accuracy (1 yours)" }),
    ).toBeVisible();
    expect(
      within(table).getByRole("columnheader", { name: "Agrees with agent (1)" }),
    ).toBeVisible();
    const answers = await screen.findByRole("table", { name: "Answers by row" }, slow);
    expect(within(answers).getByText("agent label")).toBeVisible();
    expect(
      screen.getByRole("table", { name: "blunt:1b (against agent labels)" }),
    ).toBeVisible();
  });

  it("shows no score before a contender is over, says why it waits, and can stop it", async () => {
    const { server, user, form } = await start({
      labels: [{ row: 0, value: "yes", source: "human" }],
      status: "waiting",
    });
    await user.click(within(form).getByRole("button", { name: "Start the comparison" }));
    const table = await screen.findByRole("table", { name: "Contenders" }, slow);
    const [, first] = within(table).getAllByRole("row");
    expect(first).toHaveTextContent("no machine has the model");
    expect(first).toHaveTextContent("when it finishes");
    expect(table).not.toHaveTextContent("%");
    expect(screen.queryByRole("region", { name: "Confusion" })).not.toBeInTheDocument();
    await user.click(within(first!).getByRole("button", { name: "Stop" }));
    await waitFor(() => expect(server.posts("/api/runs/run-0/stop")).toHaveLength(1), slow);
  });
});
