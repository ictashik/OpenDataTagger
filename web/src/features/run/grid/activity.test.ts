import { describe, expect, it, vi } from "vitest";
import { cell } from "../test/fakeRun";
import { Activity, FRESH_MS } from "./activity";

const leased = (row: number, column: number, seq: number) =>
  cell(row, column, { status: "leased", value: null, effective_value: null, elapsed_ms: null, seq });
const done = (row: number, column: number, seq: number, ms: number) =>
  cell(row, column, { elapsed_ms: ms, seq });

describe("activity", () => {
  it("gives a call that starts the time the last call of its column took", () => {
    const activity = new Activity();
    activity.note([done(0, 0, 1, 800), done(0, 1, 2, 5_000)], true, 0);
    activity.note([leased(1, 0, 3)], true, 10);
    expect(activity.working(leased(1, 0, 3))).toMatchObject({ since: 10, expectedMs: 800 });
    // A column not yet answered borrows the last call of any.
    activity.note([leased(1, 2, 4)], true, 20);
    expect(activity.working(leased(1, 2, 4)).expectedMs).toBe(5_000);
    expect(activity.lastCallMs()).toBe(5_000);
  });

  it("points at the cells in flight, else at the last answer", () => {
    const activity = new Activity();
    const heard = vi.fn();
    activity.subscribe(heard);
    activity.note([leased(4, 0, 1)], true, 0);
    expect(activity.frontier()).toMatchObject([{ rowIdx: 4, columnId: "col-0" }]);
    activity.note([done(4, 0, 2, 900)], true, 5);
    expect(activity.frontier()).toMatchObject([{ rowIdx: 4, columnId: "col-0" }]);
    expect(activity.answered(cell(4, 0).id, 5)).toMatchObject({ elapsedMs: 900 });
    expect(activity.answered(cell(4, 0).id, 6 + FRESH_MS)).toBeUndefined();
    expect(heard).toHaveBeenCalledTimes(2);
  });

  it("tells the pace from the cells in flight and how long calls take", () => {
    const activity = new Activity();
    expect(activity.cellsPerMin()).toBe(0);
    activity.note([done(0, 0, 1, 2_000)], true, 0);
    activity.note([leased(1, 0, 2), leased(1, 1, 3), leased(2, 0, 4)], true, 1);
    expect(activity.cellsPerMin()).toBe(90); // three calls of two seconds
  });

  it("is not set back by a block that was read before the answer", () => {
    const activity = new Activity();
    activity.note([done(0, 0, 7, 900)], true, 0);
    activity.note([leased(0, 0, 6)], false, 1);
    expect(activity.frontier()).toEqual([{ rowIdx: 0, columnId: "col-0" }]);
  });

  it("takes the speed from a loaded block, but no light: nothing just happened", () => {
    const activity = new Activity();
    activity.note([done(0, 0, 3, 1_200)], false, 0);
    expect(activity.lastCallMs()).toBe(1_200);
    expect(activity.answered(cell(0, 0).id, 0)).toBeUndefined();
    expect(activity.frontier()).toEqual([]);
  });

  it("does not take a review for a call that ended", () => {
    const activity = new Activity();
    activity.note([cell(0, 0, { seq: 9, review: { action: "accept", value: null } })], true, 0);
    expect(activity.lastCallMs()).toBeNull();
    expect(activity.frontier()).toEqual([]);
  });
});
