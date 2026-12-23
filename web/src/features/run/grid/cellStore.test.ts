import { describe, expect, it } from "vitest";
import { cell } from "../test/fakeRun";
import { CellStore, type CellView } from "./cellStore";

function deferred() {
  const calls: { from: number; answer: (cells: CellView[]) => void; fail: () => void }[] = [];
  const fetchRows = (from: number) =>
    new Promise<CellView[]>((answer, reject) => {
      calls.push({ from, answer, fail: () => reject(new Error("no")) });
    });
  return { calls, fetchRows };
}

describe("CellStore", () => {
  it("does not let a slow load overwrite a newer event", async () => {
    const { calls, fetchRows } = deferred();
    const store = new CellStore(fetchRows);
    const loading = store.load(0);
    store.apply([cell(0, 0, { seq: 9, value: "new" })]);
    calls[0].answer([cell(0, 0, { seq: 4, value: "old" }), cell(0, 1, { seq: 4 })]);
    await loading;
    expect(store.cell(0, "col-0")?.value).toBe("new");
    expect(store.columnIds()).toEqual(["col-0", "col-1"]);
    expect(store.maxSeq()).toBe(9);
  });

  it("keeps only the blocks it was asked for, and drops the oldest", async () => {
    const store = new CellStore(async (from) => [cell(from, 0)], 2);
    store.apply([cell(500, 0)]);
    expect(store.row(500)).toBeUndefined();
    store.pin(0);
    await store.load(0);
    await store.load(1);
    await store.load(2);
    expect(store.row(0)).toBeDefined();
    expect(store.row(100)).toBeUndefined();
    expect(store.row(200)).toBeDefined();
  });

  it("gives a changed row a new object and leaves the others alone", async () => {
    const store = new CellStore(async () => [cell(0, 0), cell(1, 0)]);
    await store.load(0);
    const [first, second] = [store.row(0), store.row(1)];
    store.apply([cell(0, 0, { seq: 2 })]);
    expect(store.row(0)).not.toBe(first);
    expect(store.row(1)).toBe(second);
  });

  it("remembers a failed load until it is retried", async () => {
    const { calls, fetchRows } = deferred();
    const store = new CellStore(fetchRows);
    const loading = store.load(0);
    calls[0].fail();
    await loading;
    expect(store.error()).toBeInstanceOf(Error);
    expect(store.isReady(0)).toBe(false);
    store.retryFailed();
    calls[1].answer([cell(0, 0)]);
    await Promise.resolve();
    await new Promise((r) => setTimeout(r));
    expect(store.error()).toBeNull();
    expect(store.isReady(0)).toBe(true);
  });
});
