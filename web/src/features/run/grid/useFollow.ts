/** Moves the grid with the work while tracking is on. */
import { useEffect, useRef, type RefObject } from "react";
import type { Activity, Spot } from "./activity";
import { aim, isQuick, near, spring, type Motion, type Position, type Sheet } from "./follow";

/** Spring stiffness: down settles in about 0.6 s, across a little softer. */
const DOWN = 9;
const ACROSS = 7;
/** Sideways moves are kept apart: work that wraps every row must not sway the view. */
const ACROSS_REST_MS = 1_500;

/** Whether something else moved the element from where it was `held`. */
function moved(element: HTMLElement, held: Position): boolean {
  // A lower position at the very end is the browser keeping inside the content.
  const off = (now: number, was: number, end: number) =>
    Math.abs(now - was) > 2 && !(now < was && now >= end - 2);
  return (
    off(element.scrollTop, held.top, element.scrollHeight - element.clientHeight) ||
    off(element.scrollLeft, held.left, element.scrollWidth - element.clientWidth)
  );
}

export interface Following extends Omit<Sheet, "height" | "width" | "quick"> {
  /** Where the work probably is, before any cell of it has been seen. */
  guess: Spot | null;
}

/**
 * Returns the grid's `onScroll` check: a scroll that was not made here (the
 * scroll bar) lets go, as the wheel and the keys do.
 */
export function useFollow(
  on: boolean,
  scroller: RefObject<HTMLElement | null>,
  activity: Activity,
  sheet: Following,
  letGo: () => void,
): () => void {
  const latest = useRef({ sheet, letGo });
  const again = useRef<(() => void) | null>(null);
  /** The position last set here, as the element took it. */
  const set = useRef<Position | null>(null);
  useEffect(() => {
    latest.current = { sheet, letGo };
  });

  useEffect(() => {
    if (!on) return;
    let frame = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let goal: Position = { top: 0, left: 0 };
    let down: Motion = { position: 0, velocity: 0 };
    let across: Motion = { position: 0, velocity: 0 };
    let before = 0;
    let lastAcross = -Infinity;
    let quick = false;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const put = (element: HTMLElement, { top, left }: Position) => {
      element.scrollTop = top;
      element.scrollLeft = left;
      set.current = { top: element.scrollTop, left: element.scrollLeft };
    };
    const step = (now: number) => {
      frame = 0;
      const element = scroller.current;
      if (!element) return;
      if (set.current && moved(element, set.current)) return latest.current.letGo();
      const seconds = Math.min(0.05, Math.max(0, (now - before) / 1000));
      before = now;
      down = spring(down, goal.top, DOWN, seconds);
      across = spring(across, goal.left, ACROSS, seconds);
      put(element, { top: down.position, left: across.position });
      if (down.position !== goal.top || across.position !== goal.left)
        frame = requestAnimationFrame(step);
    };
    const move = () => {
      clearTimeout(timer);
      const element = scroller.current;
      const { guess, ...rest } = latest.current.sheet;
      if (!element) return;
      const answers = rest.columns.filter((column) => column.kind === "output").length;
      quick = isQuick(activity.cellsPerMin(), answers, quick);
      const spots = activity.frontier();
      const current = { top: element.scrollTop, left: element.scrollLeft };
      const from = frame ? goal : current;
      const next = aim(
        spots.length || !guess ? spots : [guess],
        { ...rest, quick, height: element.clientHeight, width: element.clientWidth },
        from,
      );
      if (next.left !== from.left) {
        const wait = lastAcross + ACROSS_REST_MS - performance.now();
        if (wait > 0) {
          next.left = from.left;
          timer = setTimeout(move, wait);
        } else lastAcross = performance.now();
      }
      goal = next;
      if (still) return put(element, goal);
      if (!frame) {
        if (goal.top === current.top && goal.left === current.left) return;
        down = { position: current.top, velocity: 0 };
        across = { position: current.left, velocity: 0 };
        before = performance.now();
      }
      down = { ...down, position: near(down.position, goal.top, element.clientHeight) };
      set.current ??= current;
      if (!frame) frame = requestAnimationFrame(step);
    };

    const element = scroller.current;
    set.current = element ? { top: element.scrollTop, left: element.scrollLeft } : null;
    again.current = move;
    const unsubscribe = activity.subscribe(move);
    move();
    return () => {
      unsubscribe();
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      again.current = null;
      set.current = null;
    };
  }, [on, activity, scroller]);

  // The rows or the widths changed under the same work.
  const { rows, rowHeight, widths } = sheet;
  useEffect(() => again.current?.(), [rows, rowHeight, widths]);

  return () => {
    const element = scroller.current;
    if (on && element && set.current && moved(element, set.current)) latest.current.letGo();
  };
}
