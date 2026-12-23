import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp } from "@/test/renderApp";
import { cell, fakeRun, type FakeRunOptions } from "@/features/run/test/fakeRun";
import { defaultMode } from "./queue";

const slow = { timeout: 5000 };

async function open(options?: FakeRunOptions, path = "/projects/p1/review") {
  const server = fakeRun(options);
  const user = userEvent.setup();
  renderApp(path);
  const queue = await screen.findByRole("list", { name: "Queue" }, slow);
  const current = screen.getByRole("region", { name: "Current answer" });
  return { server, user, queue, current };
}

const failed = (row: number) =>
  cell(row, 0, { status: "failed", value: null, effective_value: null });

describe("review queue", () => {
  it("starts with the failed cells when there are some, and answers one by editing it", async () => {
    const cells = [cell(0, 0), failed(1), failed(2)];
    const { server, user, queue, current } = await open({ rows: 3, cells });
    expect(within(queue).getAllByRole("listitem")).toHaveLength(2);
    expect(current).toHaveTextContent("Row 2 · is_fruit");
    expect(await within(current).findByText("item 2")).toBeVisible();
    await within(current).findByText("Attempts (1)");
    await user.keyboard("e");
    await user.click(await within(current).findByRole("radio", { name: "no" }));
    await user.click(within(current).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(current).toHaveTextContent("Row 3 · is_fruit"));
    expect(server.posts().map((p) => [p.path, p.body])).toEqual([
      ["/api/cells/3/review", { action: "edit", value: "no" }],
    ]);
    expect(current).toHaveTextContent("2 of 2 · 1 reviewed");
  });

  it("accepts answers one after another and moves with J and K", async () => {
    const { user, current, server } = await open({ rows: 1, cells: [cell(0, 0), cell(0, 1)] });
    await within(current).findByRole("button", { name: /Accept/ });
    await user.keyboard("j");
    expect(current).toHaveTextContent("Row 1 · size");
    await user.keyboard("k");
    expect(current).toHaveTextContent("Row 1 · is_fruit");
    await user.keyboard("a");
    await waitFor(() => expect(current).toHaveTextContent("Row 1 · size"));
    await within(current).findByRole("button", { name: /Accept/ });
    await user.keyboard("a");
    expect(await screen.findByText("All done for now")).toBeVisible();
    expect(screen.getByText("You reviewed 2 answers.")).toBeVisible();
    expect(server.posts()).toHaveLength(2);
  });

  it("test_i2_shows_the_row_and_column_the_run_started_with", async () => {
    const { current, queue, server } = await open({
      rows: 1,
      cells: [cell(0, 0), cell(0, 1)],
      projectChanged: true,
    });
    expect(await within(current).findByText("item 1")).toBeVisible();
    await waitFor(() => expect(current).toHaveTextContent("Row 1 · is_fruit"));
    expect(queue).not.toHaveTextContent("renamed_since");
    expect(server.sent.map((s) => s.path)).not.toContain("/api/projects/p1/rows");
  });

  it("test_i5_looking_at_the_queue_only_reads", async () => {
    const { server, user } = await open();
    await user.keyboard("jjk");
    expect(server.posts()).toEqual([]);
  });

  it("says when nothing is flagged, and offers the unreviewed answers", async () => {
    fakeRun();
    const user = userEvent.setup();
    renderApp("/projects/p1/review?show=flagged");
    expect(await screen.findByText("Nothing to review", undefined, slow)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Check unreviewed answers" }));
    expect(await screen.findByRole("list", { name: "Queue" }, slow)).toBeInTheDocument();
  });
});

describe("defaultMode", () => {
  const counts = { total: 2, pending: 0, leased: 0, done: 2, skipped: 0, failed: 0, blocked: 0, cancelled: 0 };
  it("puts what needs a person first", () => {
    expect(defaultMode({ needs_review: 3, counts })).toBe("flagged");
    expect(defaultMode({ needs_review: 0, counts: { ...counts, failed: 1 } })).toBe("failed");
    expect(defaultMode({ needs_review: 0, counts })).toBe("all");
  });
});
