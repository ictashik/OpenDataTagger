import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { fakeRun } from "@/features/run/test/fakeRun";
import { renderApp } from "@/test/renderApp";

const slow = { timeout: 5000 };

const column = (name: string, over: Record<string, unknown> = {}) => ({
  column_id: `id-${name}`,
  name,
  answered: 4,
  distinct_values: 2,
  values: [
    { value: "warm", count: 3 },
    { value: "cold", count: 1 },
  ],
  failed: 0,
  blocked: 0,
  pending: 0,
  cancelled: 0,
  rejected: 0,
  ...over,
});

/** The fake run, with counts that the test can change. */
function withCounts(columns: () => unknown[]) {
  const server = fakeRun();
  const rest = globalThis.fetch;
  const asked: string[] = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    if (new URL(request.url).pathname !== "/api/runs/r1/counts") return rest(request);
    asked.push(request.method);
    return Response.json({ columns: columns() });
  });
  return { server, asked };
}

describe("counts per answer", () => {
  it("counts nothing until asked, then shows each column's values", async () => {
    const user = userEvent.setup();
    const { server, asked } = withCounts(() => [
      column("tone", { failed: 2, pending: 5 }),
      column("note", {
        distinct_values: 40,
        values: Array.from({ length: 30 }, (_, i) => ({ value: `text ${i}`, count: 1 })),
      }),
    ]);
    renderApp("/runs/r1");
    const toggle = await screen.findByRole("button", { name: /Counts per answer/ }, slow);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(asked).toEqual([]);

    await user.click(toggle);
    const tone = await screen.findByRole("listitem", { name: "tone" }, slow);
    const [warm, cold] = within(within(tone).getByRole("list")).getAllByRole("listitem");
    expect(warm).toHaveTextContent("warm3 75%");
    expect(cold).toHaveTextContent("cold1 25%");
    expect(tone).toHaveTextContent("5 waiting · 2 failed");
    expect(screen.getByRole("listitem", { name: "note" })).toHaveTextContent(
      "40 different answers, none of them repeated.",
    );
    expect(asked).toEqual(["GET"]);
    expect(server.posts()).toEqual([]);
  });

  it("follows the run while open, and stays open for the next one", async () => {
    const user = userEvent.setup();
    let answered = 4;
    const { server, asked } = withCounts(() => [column("tone", { answered })]);
    const first = renderApp("/runs/r1");
    await user.click(await screen.findByRole("button", { name: /Counts per answer/ }, slow));
    await screen.findByText("4 answered", undefined, slow);
    await waitFor(() => expect(server.stream()).toBeDefined());

    answered = 5;
    const summary = await (await fetch(new Request("http://localhost/api/runs/r1"))).json();
    act(() => server.stream().emit("summary", { ...summary, last_seq: summary.last_seq + 1 }));
    await screen.findByText("5 answered", undefined, { timeout: 8000 });
    expect(asked.length).toBe(2);

    first.unmount();
    renderApp("/runs/r1");
    expect(await screen.findByRole("button", { name: /Counts per answer/ }, slow)).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  }, 15_000);
});
