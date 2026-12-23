import { describe, expect, it } from "vitest";
import { aim, isQuick, near, spring, type Motion, type Sheet } from "./follow";

const outputs = (n: number) =>
  Array.from({ length: n }, (_, i) => ({ id: `o${i}`, kind: "output" as const }));

/** One input of 160 px and `n` answers of 190 px in a 936 by 628 grid. */
function sheet(n: number, over: Partial<Sheet> = {}): Sheet {
  return {
    rows: Array.from({ length: 1000 }, (_, i) => i),
    rowHeight: 28,
    columns: [{ id: "in", kind: "input" }, ...outputs(n)],
    widths: [160, ...Array<number>(n).fill(190)],
    height: 628,
    width: 936,
    ...over,
  };
}
const at = (rowIdx: number, column = 0) => ({ rowIdx, columnId: `o${column}` });
const origin = { top: 0, left: 0 };

describe("where tracking looks", () => {
  it("puts the work below the middle of the rows", () => {
    // 600 px of rows: the line is 360 down.
    expect(aim([at(500)], sheet(2), origin).top).toBe(500 * 28 - 360);
  });

  it("creeps down a row as its answers fill", () => {
    expect(aim([at(500, 1)], sheet(2), origin).top).toBe(500.5 * 28 - 360);
  });

  it("takes the middle of the cells in flight, not a lone retry", () => {
    expect(aim([at(5), at(500), at(501)], sheet(2), origin).top).toBe(500 * 28 - 360);
  });

  it("does not step back for a straggler, and does for a real move back", () => {
    const from = { top: 500 * 28 - 360, left: 0 };
    expect(aim([at(498)], sheet(2), from).top).toBe(from.top);
    expect(aim([at(100)], sheet(2), from).top).toBe(100 * 28 - 360);
  });

  it("stays inside the rows, and where it is for rows it is not shown", () => {
    expect(aim([at(2)], sheet(2), origin).top).toBe(0);
    expect(aim([at(999)], sheet(2), origin).top).toBe(1000 * 28 - 600);
    expect(aim([at(5000)], sheet(2), { top: 7, left: 3 })).toEqual({ top: 7, left: 3 });
    expect(aim([], sheet(2), { top: 7, left: 3 })).toEqual({ top: 7, left: 3 });
  });

  it("does not move sideways while every answer is on screen", () => {
    // 160 + 2 × 190 fits in the 872 px beside the row numbers.
    expect(aim([at(500, 1)], sheet(2), origin).left).toBe(0);
  });

  it("goes to the column in work only when it is off screen", () => {
    const wide = sheet(8); // 1680 px of columns, 872 px to show them
    expect(aim([at(5, 1)], wide, origin).left).toBe(0);
    expect(aim([at(5, 5)], wide, origin).left).toBe(808); // the end of the table
    expect(aim([at(5, 0)], wide, { top: 0, left: 808 }).left).toBe(160 - 48);
  });

  it("holds on the first answers when rows finish too fast to follow", () => {
    const quick = sheet(8, { quick: true });
    expect(aim([at(5, 6)], quick, origin).left).toBe(112);
    expect(aim([at(6, 0)], quick, { top: 0, left: 112 }).left).toBe(112);
  });

  it("calls a row under a second and a half quick, and calm again over two and a half", () => {
    expect(isQuick(480, 8, false)).toBe(true); // 1 s a row
    expect(isQuick(150, 8, false)).toBe(false); // 3.2 s a row: followed sideways
    expect(isQuick(240, 8, false)).toBe(false); // 2 s a row
    expect(isQuick(240, 8, true)).toBe(true);
    expect(isQuick(150, 8, true)).toBe(false);
    expect(isQuick(0, 8, true)).toBe(true); // no rate yet
  });
});

describe("the spring", () => {
  const run = (start: Motion, target: number) => {
    let motion = start;
    const seen = [motion.position];
    for (let i = 0; i < 120; i++) {
      motion = spring(motion, target, 9, 1 / 60);
      seen.push(motion.position);
    }
    return { motion, seen };
  };

  it("eases out of rest and into its target without passing it", () => {
    const { motion, seen } = run({ position: 0, velocity: 0 }, 1000);
    expect(motion).toEqual({ position: 1000, velocity: 0 });
    const steps = seen.slice(1).map((value, i) => value - seen[i]);
    expect(Math.min(...steps)).toBeGreaterThanOrEqual(0);
    expect(steps[0]).toBeLessThan(steps[5]); // it gathers speed
    expect(Math.max(...seen)).toBe(1000);
  });

  it("stops at a target that moved closer than it can brake", () => {
    const { seen } = run({ position: 0, velocity: 5000 }, 100);
    expect(Math.max(...seen)).toBe(100);
  });

  it("jumps most of a long way first", () => {
    expect(near(0, 500, 600)).toBe(0);
    expect(near(0, 50_000, 600)).toBe(49_400);
    expect(near(50_000, 0, 600)).toBe(600);
  });
});
