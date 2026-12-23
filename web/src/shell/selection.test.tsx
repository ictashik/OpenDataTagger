/** How the selected item looks (#86): a filled container with a full border, never a one-sided bar. */
import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { fakeRun } from "@/features/run/test/fakeRun";
import { renderApp } from "@/test/renderApp";

const RING = "shadow-[inset_0_0_0_1px_var(--accent)]";

const sources = import.meta.glob<string>(["../**/*.tsx", "!../**/*.test.tsx"], {
  query: "?raw",
  import: "default",
  eager: true,
});

async function marked(): Promise<string[]> {
  const rail = await screen.findByRole("navigation", { name: "Main" });
  // The project's links arrive with the run.
  await within(rail).findByRole("link", { name: "Runs" });
  return within(rail)
    .getAllByRole("link")
    .filter((link) => link.classList.contains(RING) && link.classList.contains("bg-panel"))
    .map((link) => link.textContent ?? "");
}

describe("selection", () => {
  it("draws the current screen's rail item as a filled, bordered container", async () => {
    renderApp("/projects/p1/columns");
    expect(await marked()).toEqual(["Columns"]);
  });

  it("marks Runs the same way on a run screen", async () => {
    fakeRun();
    renderApp("/runs/r1");
    expect(await marked()).toEqual(["Runs"]);
  });

  it("uses no one-sided inset bar anywhere", () => {
    expect(Object.keys(sources).length).toBeGreaterThan(50);
    // An inset shadow with an x or y offset paints one side only.
    const oneSided = Object.entries(sources)
      .filter(([, source]) => /shadow-\[inset_(?!0_0_)/.test(source))
      .map(([file]) => file);
    expect(oneSided).toEqual([]);
  });
});
