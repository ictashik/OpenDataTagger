import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderApp } from "@/test/renderApp";
import { fakeRun } from "@/features/run/test/fakeRun";

const slow = { timeout: 5000 };

beforeEach(() => {
  // cmdk measures and scrolls; jsdom does neither.
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  Element.prototype.scrollIntoView = () => {};
});

async function open() {
  const server = fakeRun();
  const user = userEvent.setup();
  const app = renderApp("/runs/r1");
  const grid = await screen.findByRole("grid", { name: "Run rows" }, slow);
  await within(grid).findByRole("columnheader", { name: /is_fruit/ }, slow);
  return { server, user, ...app };
}

const palette = () => screen.findByRole("dialog", { name: "Commands" }, slow);

describe("command palette", () => {
  it("opens with Ctrl K and runs a command of the screen", async () => {
    const { server, user } = await open();
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await palette();
    await waitFor(() => expect(within(dialog).getByRole("combobox")).toHaveFocus());
    await user.keyboard("pause{Enter}");
    await waitFor(() => expect(server.posts().map((p) => p.path)).toEqual(["/api/runs/r1/pause"]));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("offers the selected cell's actions", async () => {
    const { server, user } = await open();
    await user.keyboard("j");
    await within(screen.getByRole("group", { name: "Selected cell" })).findByRole("button", {
      name: /Accept/,
    });
    await user.keyboard("{Meta>}k{/Meta}");
    await user.click(within(await palette()).getByRole("option", { name: /Accept answer/ }));
    await waitFor(() =>
      expect(server.posts().map((p) => p.path)).toEqual(["/api/cells/1/review"]),
    );
  });

  it("goes to another screen of the project", async () => {
    const { user, router } = await open();
    await user.keyboard("{Control>}k{/Control}");
    await user.click(within(await palette()).getByRole("option", { name: "Go to Review" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/projects/p1/review"));
  });

  it("shows help with ?, but not while typing", async () => {
    const { user } = await open();
    await user.type(screen.getByLabelText("Go to row"), "?");
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.tab();
    await user.keyboard("?");
    const help = await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
    expect(help).toHaveTextContent("Pause or resume, when the grid has focus");
    // Keys behind the dialog stay quiet.
    await user.keyboard("j");
    expect(screen.queryByRole("gridcell", { selected: true })).toBeNull();
  });
});
