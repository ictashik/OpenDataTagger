import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { components } from "@/api/client";
import { cell, fakeRun, type FakeRunOptions } from "@/features/run/test/fakeRun";
import { renderApp } from "@/test/renderApp";

type Vote = components["schemas"]["Vote"];
const slow = { timeout: 5000 };

const vote = (id: number, role: string, value: string, over: Partial<Vote> = {}): Vote => ({
  id,
  role,
  value,
  explanation: null,
  sure: null,
  machine: "box-a",
  model: "tiny",
  prompt_tokens: 12,
  completion_tokens: 3,
  elapsed_ms: 900,
  created_at: "2026-01-02T00:00:00+00:00",
  ...over,
});

/** fakeRun, with `votes` on every cell detail the server would send. */
function fakeRunVotes(votes: Vote[], options?: FakeRunOptions) {
  const server = fakeRun(options);
  const inner = globalThis.fetch as unknown as typeof fetch;
  vi.stubGlobal("fetch", async (request: Request) => {
    const response = await inner(request);
    if (!/^\/api\/cells\/\d+$/.test(new URL(request.url).pathname)) return response;
    const data = (await response.json()) as Record<string, unknown>;
    return Response.json({ ...data, votes });
  });
  return server;
}

/** The run screen with the first cell selected. */
async function openCell(votes: Vote[] = [], options?: FakeRunOptions) {
  const server = fakeRunVotes(votes, options);
  const user = userEvent.setup();
  renderApp("/runs/r1");
  const grid = await screen.findByRole("grid", { name: "Run rows" }, slow);
  await within(grid).findByRole("columnheader", { name: /is_fruit/ }, slow);
  await user.keyboard("j");
  const panel = screen.getByRole("group", { name: "Selected cell" });
  return { server, user, panel };
}

describe("the quality inspector panel", () => {
  it("lists every vote with its role, value, machine and model", async () => {
    const votes = [
      vote(1, "answer", "yes", { sure: true }),
      vote(2, "voter", "no", { machine: "box-b", model: "other", sure: false }),
      vote(3, "verdict", "yes", { machine: "box-c", model: "checker" }),
    ];
    const { panel } = await openCell(votes);
    const section = await screen.findByRole("region", { name: "Votes" }, slow);
    expect(section).toHaveTextContent("the run's model's first answer · yes · box-a · tiny · sure");
    expect(section).toHaveTextContent("a voter's answer · no · box-b · other · not sure");
    expect(section).toHaveTextContent("a checker's verdict · yes · box-c · checker");
    expect(panel).toHaveTextContent("Row 1 · is_fruit");
  });

  it("names each item of a list beside its verdict, with why it was rejected", async () => {
    fakeRunVotes([
      vote(1, "answer", '["apple","brick","cherry"]'),
      vote(2, "verdict", "yes", { explanation: "fine", machine: "box-c" }),
      vote(3, "verdict", "no", { explanation: "not a fruit", machine: "box-c" }),
    ]);
    // The run froze the column as one verified item by item.
    const inner = globalThis.fetch as unknown as typeof fetch;
    vi.stubGlobal("fetch", async (request: Request) => {
      const response = await inner(request);
      if (!new URL(request.url).pathname.endsWith("/runs/r1/columns")) return response;
      const data = (await response.json()) as components["schemas"]["RunColumnsOut"];
      for (const output of data.outputs) {
        output.spec.extra = { quality: { verify: { by: ["checker"], items: true } } };
      }
      return Response.json(data);
    });
    const user = userEvent.setup();
    renderApp("/runs/r1");
    const grid = await screen.findByRole("grid", { name: "Run rows" }, slow);
    await within(grid).findByRole("columnheader", { name: /is_fruit/ }, slow);
    await user.keyboard("j");

    const section = await screen.findByRole("region", { name: "Votes" }, slow);
    await within(section).findByText("on item 2, brick", { exact: false }, slow);
    const [, first, second] = within(section).getAllByRole("listitem");
    expect(first).toHaveTextContent("a checker's verdict on item 1, apple · yes · box-c");
    expect(first).not.toHaveTextContent("fine");
    expect(second).toHaveTextContent("a checker's verdict on item 2, brick · no · box-c");
    expect(second).toHaveTextContent("not a fruit");
  });

  it("translates each flag shape the engine writes", async () => {
    const shapes: [string, string][] = [
      [
        "escalation failed: timed out",
        "The escalation was given up (timed out). The cell holds the first answer; check it.",
      ],
      [
        "only 2 of 3 answered",
        "Only 2 of the 3 calls this column needs were answered. The winner was counted from them; check it.",
      ],
      ["disagreement: yes 2, no 1", "The answers disagreed: yes 2, no 1. Fewer agreed than the column asks for; check it."],
      ["verify: the note says no", "A checker said the answer is wrong: the note says no. Check it."],
      ["unverified: timed out", "The checker was given up (timed out), so the answer went unchecked. Check it."],
    ];
    for (const [flag, words] of shapes) {
      cleanup();
      const { panel } = await openCell([], { rows: 1, cells: [cell(0, 0, { flag })] });
      expect(await within(panel).findByText(words, undefined, slow)).toBeVisible();
    }
  });

  it("leaves a flag shape it does not know as it is", async () => {
    const { panel } = await openCell([], { rows: 1, cells: [cell(0, 0, { flag: "something else" })] });
    expect(await within(panel).findByText("something else", undefined, slow)).toBeVisible();
  });

  it("shows nothing for a plain cell", async () => {
    await openCell([]);
    expect(screen.queryByRole("region", { name: "Votes" })).toBeNull();
  });

  it("shares the cell fetch with the inspector", async () => {
    const { server } = await openCell([vote(1, "answer", "yes")]);
    await screen.findByRole("region", { name: "Votes" }, slow);
    const fetched = server.sent.filter((s) => s.path === "/api/cells/1" && s.method === "GET");
    expect(fetched).toHaveLength(1);
  });
});