import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { column, fakeApi, project } from "@/features/projects/fakeApi";
import { renderApp } from "@/test/renderApp";
import type { Graph } from "./wires";

/** What React Flow needs of a browser to measure a node and draw its wires. */
beforeEach(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      private report: ResizeObserverCallback;
      constructor(report: ResizeObserverCallback) {
        this.report = report;
      }
      observe(target: Element) {
        // Later, as a browser does: React Flow is not ready to be told at once.
        setTimeout(() => {
          this.report([{ target } as ResizeObserverEntry], this as unknown as ResizeObserver);
        });
      }
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal(
    "DOMMatrixReadOnly",
    class {
      m22 = 1;
    },
  );
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(200);
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(100);
});

const graph = (): Graph => ({
  inputs: ["title", "notes"],
  default_inputs: ["title"],
  columns: [
    {
      id: "c1",
      name: "topic",
      version: 1,
      type: "text",
      image: false,
      context_setting: null,
      context: ["title"],
      default_context: ["title"],
      condition: null,
      x: 340,
      y: 40,
      placed: "auto",
    },
    {
      id: "c2",
      name: "urgent",
      version: 3,
      type: "bool",
      image: false,
      context_setting: ["topic"],
      context: ["topic"],
      default_context: ["title", "topic"],
      condition: { field: "notes", op: "==", value: "x", default: "no", send_context: false },
      x: 640,
      y: 240,
      placed: "saved",
    },
  ],
});

const columnPatch = {
  id: "c2",
  name: "urgent",
  position: 1,
  archived: false,
  version: 4,
  version_id: "v4",
  spec: {},
};

function server(found: Graph = graph()) {
  return fakeApi({
    "GET /api/projects/p1": project,
    "GET /api/projects/p1/graph": found,
    "GET /api/projects/p1/columns": [],
    "PATCH /api/columns/c2": columnPatch,
    "PUT /api/columns/c2/position": () => new Response(null, { status: 204 }),
  });
}

const node = async (name: string) => screen.findByRole("group", { name: `Column ${name}` });

describe("the graph view", () => {
  it("shows the data and each column with what it is given", async () => {
    server();
    renderApp("/projects/p1/columns/graph");
    const urgent = await node("urgent");
    expect(urgent).toHaveTextContent("Yes or no · version 3");
    expect(urgent).toHaveTextContent("1 chosen");
    expect(urgent).toHaveTextContent("only when notes equals “x”");
    expect(await node("topic")).toHaveTextContent("default (1)");
    const data = screen.getByRole("group", { name: "Data columns" });
    expect(data).toHaveTextContent("title");
    expect(data).toHaveTextContent("notesnot sent by default");
    // The list is one click away, and the rail still says Columns.
    const views = screen.getByRole("navigation", { name: "Column views" });
    expect(within(views).getByRole("link", { name: "List" })).toHaveAttribute(
      "href",
      "/projects/p1/columns",
    );
  });

  it("opens a column's editor from its node", async () => {
    const user = userEvent.setup();
    server();
    const { router } = renderApp("/projects/p1/columns/graph");
    await node("urgent");
    await user.click(screen.getByRole("link", { name: "Edit urgent" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/projects/p1/columns"));
    expect(router.state.location.search).toBe("?column=c2");
  });

  it("removes a selected wire with Delete, saving the column, and can undo", async () => {
    const user = userEvent.setup();
    const calls = server();
    renderApp("/projects/p1/columns/graph");
    const wire = await screen.findByRole("group", { name: "notes decides whether urgent runs" });
    wire.focus();
    await user.keyboard("{Enter}");
    await user.keyboard("{Delete}");
    const patches = () => calls.filter((c) => c.method === "PATCH").map((c) => c.body);
    await waitFor(() => expect(patches()).toEqual([{ condition: null }]));
    expect(await screen.findByText(/urgent no longer has a condition\./)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() =>
      expect(patches()[1]).toEqual({
        condition: { field: "notes", op: "==", value: "x", default: "no", send_context: false },
      }),
    );
  });

  it("moves a node with the arrow keys, saving only its position", async () => {
    const user = userEvent.setup();
    const calls = server();
    renderApp("/projects/p1/columns/graph");
    const urgent = await node("urgent");
    urgent.focus();
    await user.keyboard("{Enter}");
    await user.keyboard("{ArrowRight}");
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PUT")).toMatchObject({
        path: "/api/columns/c2/position",
        body: { x: 645, y: 240 },
      }),
    );
    expect(calls.filter((c) => c.method === "PATCH")).toEqual([]);
  });

  it("never opens the editor on settings from before a wire was cut", async () => {
    const user = userEvent.setup();
    const condition = { field: "notes", op: "==", value: "x", default: "no", send_context: false };
    let urgent = { ...column("c2", "urgent", { condition }), position: 1 };
    fakeApi({
      "GET /api/projects/p1": project,
      "GET /api/projects/p1/graph": graph(),
      "GET /api/projects/p1/columns": () => [urgent],
      "PATCH /api/columns/c2": () => {
        urgent = { ...urgent, version: 2, version_id: "v2", spec: { ...urgent.spec, condition: null } };
        return urgent;
      },
    });
    // The list first, so that its columns are cached.
    renderApp("/projects/p1/columns?column=c2");
    const only = () => screen.getByRole("checkbox", { name: "Only answer some rows" });
    await waitFor(() => expect(only()).toBeChecked());
    await user.click(screen.getByRole("link", { name: "Graph" }));

    const wire = await screen.findByRole("group", { name: "notes decides whether urgent runs" });
    wire.focus();
    await user.keyboard("{Enter}");
    await user.keyboard("{Delete}");
    await screen.findByText(/Saved as a new version/);
    await user.click(screen.getByRole("link", { name: "Edit urgent" }));

    await waitFor(() => expect(only()).not.toBeChecked());
    const editor = screen.getByRole("form", { name: "Column settings" });
    expect(within(editor).getByRole("status")).toHaveTextContent("Saved");
  });

  it("says so when there are no columns", async () => {
    server({ inputs: [], default_inputs: [], columns: [] });
    renderApp("/projects/p1/columns/graph");
    expect(await screen.findByText("No columns yet")).toBeInTheDocument();
  });
});
