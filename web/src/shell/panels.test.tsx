import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { fakeRun } from "@/features/run/test/fakeRun";
import { renderApp } from "@/test/renderApp";
import type { InspectorPanelProps } from "./features";

vi.mock("./InspectorPanels", () => ({
  InspectorPanels: ({ runId, projectId, columnName, cell }: InspectorPanelProps) => (
    <p>
      panel of {projectId} {runId} {columnName} row {cell.row_idx}
    </p>
  ),
}));

describe("inspector panels", () => {
  it("are given the selected cell", async () => {
    fakeRun();
    const user = userEvent.setup();
    renderApp("/runs/r1");
    const slow = { timeout: 5000 };
    const grid = await screen.findByRole("grid", { name: "Run rows" }, slow);
    await within(grid).findByRole("columnheader", { name: /is_fruit/ }, slow);
    await user.keyboard("j");
    expect(await screen.findByText(/^panel of \S+ r1 is_fruit row 0$/, undefined, slow))
      .toBeVisible();
  });
});
