import { describe, expect, it } from "vitest";
import {
  apply,
  connect,
  describe as inWords,
  disconnect,
  inverse,
  nameFor,
  sourceOf,
  wiresOf,
  type Graph,
  type GraphColumn,
} from "./wires";

function column(id: string, fields: Partial<GraphColumn> = {}): GraphColumn {
  return {
    id,
    name: id,
    version: 1,
    type: "text",
    image: false,
    context_setting: null,
    context: fields.default_context ?? [],
    default_context: [],
    condition: null,
    x: 0,
    y: 0,
    placed: "auto",
    ...fields,
  };
}

/** Data `title`, `kind`; three outputs on the default context. */
const graph: Graph = {
  inputs: ["title", "kind"],
  default_inputs: ["title", "kind"],
  columns: [
    column("topic", { default_context: ["title", "kind"] }),
    column("summary", { default_context: ["title", "kind", "topic"] }),
    column("urgent", { default_context: ["title", "kind", "topic", "summary"] }),
  ],
};

const condition = {
  field: "kind",
  op: "==",
  value: "a",
  default: "-",
  send_context: true,
} as const;

const only = (changes: ReturnType<typeof disconnect>) => {
  expect(changes).toHaveLength(1);
  return changes[0]!;
};

describe("wires", () => {
  it("are each column's context and its condition's field", () => {
    const two = apply(graph, { columnId: "summary", body: { context: ["topic"], condition } });
    expect(wiresOf(two).filter((w) => w.target === "summary")).toEqual([
      { kind: "context", name: "topic", target: "summary" },
      { kind: "condition", name: "kind", target: "summary" },
    ]);
  });

  it("run from the data or an earlier column only", () => {
    expect(nameFor(graph, { column: "topic" }, "summary")).toBe("topic");
    expect(nameFor(graph, { input: 1 }, "topic")).toBe("kind");
    expect(nameFor(graph, { column: "summary" }, "summary")).toBeNull();
    expect(nameFor(graph, { column: "urgent" }, "summary")).toBeNull();
    expect(connect(graph, { column: "urgent" }, "topic", "context")).toBeNull();
    expect(connect(graph, { column: "urgent" }, "topic", "condition")).toBeNull();
  });

  it("let an earlier output shadow a data column of its name", () => {
    const shadowed: Graph = { ...graph, inputs: ["topic"] };
    expect(sourceOf(shadowed, "summary", "topic")).toEqual({ column: "topic" });
    expect(sourceOf(shadowed, "topic", "topic")).toEqual({ input: 0 });
    expect(nameFor(shadowed, { input: 0 }, "summary")).toBeNull();
  });

  it("leave a condition on a later or unknown column findable or not drawn", () => {
    expect(sourceOf(graph, "topic", "summary")).toEqual({ column: "summary" });
    expect(sourceOf(graph, "topic", "gone")).toBeNull();
  });

  it("removed, choose what is left; removed altogether, choose nothing", () => {
    const cut = only(disconnect(graph, [{ kind: "context", name: "title", target: "summary" }]));
    expect(cut).toEqual({ columnId: "summary", body: { context: ["kind", "topic"] } });

    const none = only(
      disconnect(graph, [
        { kind: "context", name: "title", target: "topic" },
        { kind: "context", name: "kind", target: "topic" },
      ]),
    );
    expect(none.body).toEqual({ context: [] });
  });

  it("added back until nothing is left out, return to the default", () => {
    const less = apply(graph, { columnId: "summary", body: { context: ["kind", "topic"] } });
    expect(connect(less, { input: 0 }, "summary", "context")).toEqual({
      columnId: "summary",
      body: { context: null },
    });
    const none = apply(graph, { columnId: "summary", body: { context: [] } });
    expect(connect(none, { column: "topic" }, "summary", "context")?.body).toEqual({
      context: ["topic"],
    });
    expect(connect(graph, { column: "topic" }, "summary", "context")).toBeNull();
  });

  it("make a condition that skips no row with a value, or move the one there is", () => {
    expect(connect(graph, { column: "topic" }, "urgent", "condition")?.body.condition).toEqual({
      field: "topic",
      op: "is_not_empty",
      value: "",
      default: "N/A",
      send_context: false,
    });
    const set = apply(graph, { columnId: "urgent", body: { condition } });
    expect(connect(set, { column: "topic" }, "urgent", "condition")?.body.condition).toEqual({
      ...condition,
      field: "topic",
    });
    expect(connect(set, { input: 1 }, "urgent", "condition")).toBeNull();
    const cut = only(disconnect(set, [{ kind: "condition", name: "kind", target: "urgent" }]));
    expect(cut.body).toEqual({ condition: null });
  });

  it("make one change per column however many are cut", () => {
    const set = apply(graph, { columnId: "urgent", body: { condition } });
    const changes = disconnect(set, [
      { kind: "context", name: "title", target: "urgent" },
      { kind: "condition", name: "kind", target: "urgent" },
      { kind: "context", name: "kind", target: "summary" },
    ]);
    expect(changes).toEqual([
      { columnId: "summary", body: { context: ["title", "topic"] } },
      { columnId: "urgent", body: { context: ["kind", "topic", "summary"], condition: null } },
    ]);
  });

  it("can be put back exactly", () => {
    const set = apply(graph, { columnId: "urgent", body: { context: ["topic"], condition } });
    const change = only(disconnect(set, [{ kind: "condition", name: "kind", target: "urgent" }]));
    const back = inverse(set, change);
    expect(back).toEqual({ columnId: "urgent", body: { condition } });
    expect(apply(apply(set, change), back)).toEqual(set);
    const wire = connect(graph, { input: 0 }, "summary", "condition")!;
    expect(inverse(graph, wire).body).toEqual({ condition: null });
  });

  it("resolve a list that matches nothing as the run does: to the default", () => {
    const lost = apply(graph, { columnId: "summary", body: { context: ["gone"] } });
    expect(lost.columns[1]!.context).toEqual(["title", "kind", "topic"]);
  });

  it("say what a change does", () => {
    const cut = only(disconnect(graph, [{ kind: "context", name: "title", target: "summary" }]));
    expect(inWords(graph, cut)).toBe("summary is no longer given title.");
    const wire = connect(graph, { column: "topic" }, "urgent", "condition")!;
    expect(inWords(graph, wire)).toBe("urgent now only runs when topic is not empty.");
  });
});
