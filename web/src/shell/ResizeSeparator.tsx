/**
 * Side panels whose width the person chooses: drag the separator, or focus it
 * and use the arrow keys; double-click or Enter brings back the default. The
 * width is remembered in the browser, under one key per panel.
 *
 * `usePanelWidth` owns the width and hands back a `style` carrying it as the
 * CSS variable `--odt-panel-<key>`. The page's grid template uses the variable
 * as the panel's track, so the grid still does the layout.
 */
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
  type KeyboardEvent,
  type PointerEvent,
} from "react";
import { cn } from "@/lib/cn";

const PREFIX = "odt.panel.";
/** Pixels one arrow-key press moves the separator; Shift presses four times. */
const STEP = 8;
/** No panel takes more than this share of the window, whatever was remembered. */
const SHARE = 0.4;
/** How wide the separator is (`w-1.5`). */
const THICKNESS = 6;

interface Bounds {
  min: number;
  max: number;
  initial: number;
}

function clamp(width: number, min: number, max: number): number {
  return Math.min(Math.max(Math.round(width), min), max);
}

/** The remembered width, or null for the default. */
function read(storageKey: string): number | null {
  try {
    const width = Number(window.localStorage.getItem(storageKey) ?? NaN);
    return Number.isFinite(width) && width > 0 ? width : null;
  } catch {
    // Storage can be blocked. A chosen width then lasts until reload.
    return null;
  }
}

function write(storageKey: string, width: number | null): void {
  try {
    if (width === null) window.localStorage.removeItem(storageKey);
    else window.localStorage.setItem(storageKey, String(width));
  } catch {
    // As above.
  }
}

function onWindowResize(changed: () => void) {
  window.addEventListener("resize", changed);
  return () => window.removeEventListener("resize", changed);
}

export interface PanelWidth {
  /** The width shown: the chosen one, kept within `min` and `max`. */
  width: number;
  min: number;
  /** The panel's own maximum, or less in a narrow window. */
  max: number;
  /** Inline style setting `--odt-panel-<key>`, for the page's grid template. */
  style: CSSProperties;
  /** Sets the width, kept within the bounds, and remembers it. */
  set(width: number): void;
  /** Back to the default width. */
  reset(): void;
}

/**
 * A panel width the person can change, remembered in the browser. `key` names
 * the panel; each panel keeps its own stored width.
 */
export function usePanelWidth(key: string, { min, max, initial }: Bounds): PanelWidth {
  const storageKey = PREFIX + key;
  const [chosen, setChosen] = useState(() => read(storageKey));
  const share = useSyncExternalStore(onWindowResize, () => Math.round(window.innerWidth * SHARE));
  const limit = clamp(share, min, max);
  // A narrow window narrows what is shown, not what is remembered.
  const width = clamp(chosen ?? initial, min, limit);
  const set = useCallback(
    (next: number) => {
      const kept = clamp(next, min, limit);
      setChosen(kept);
      write(storageKey, kept);
    },
    [min, limit, storageKey],
  );
  const reset = useCallback(() => {
    setChosen(null);
    write(storageKey, null);
  }, [storageKey]);
  const style = { [`--odt-panel-${key}`]: `${width}px` } as CSSProperties;
  return { width, min, max: limit, style, set, reset };
}

/**
 * The separator itself: a focusable `role="separator"` along the panel's edge.
 * Arrow keys move it (Shift: four times as far), Home and End go to the bounds,
 * Enter or a double-click restores the default width.
 *
 * It is positioned over the page's grid, which must be `relative`. In a grid of
 * several rows, `className` names the rows it runs along.
 */
export function ResizeSeparator({
  label,
  panel,
  side,
  gap = 0,
  className,
}: {
  /** The accessible name, naming the panel. */
  label: string;
  panel: PanelWidth;
  /** Which side of the separator the panel is on. */
  side: "left" | "right";
  /** The grid's column gap in pixels; the separator sits in the middle of it. */
  gap?: number;
  className?: string;
}) {
  // Moving right widens a panel on the left and narrows one on the right.
  const direction = side === "left" ? 1 : -1;
  const [dragging, setDragging] = useState(false);
  // Removes the drag listeners, also when the separator goes away mid-drag.
  const stop = useRef<(() => void) | null>(null);
  useEffect(() => () => stop.current?.(), []);

  // Without a gap it sits just right of the edge, clear of the scrollbar left of it.
  const inset = gap ? (gap - THICKNESS) / 2 : 0;
  const left =
    side === "left"
      ? `${panel.width + inset}px`
      : `calc(100% - ${panel.width + gap - inset}px)`;

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    // The default is not prevented: the browser's own focus draws no focus ring
    // for a mouse, unlike focus() from here.
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      // Without capture the window listeners still see the drag.
    }
    stop.current?.();
    const from = panel.width;
    const start = event.clientX;
    const pointer = event.pointerId;
    const move = (motion: globalThis.PointerEvent) => {
      if (motion.pointerId === pointer) panel.set(from + direction * (motion.clientX - start));
    };
    const noSelection = (selection: Event) => selection.preventDefault();
    const done = () => {
      stop.current = null;
      setDragging(false);
      window.removeEventListener("selectstart", noSelection);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
    };
    const end = (last: globalThis.PointerEvent) => {
      if (last.pointerId === pointer) done();
    };
    stop.current = done;
    setDragging(true);
    window.addEventListener("selectstart", noSelection);
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
  };

  // Handled keys are prevented, so the screens' own shortcuts leave them alone.
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return; // the browser's
    const step = direction * (event.shiftKey ? STEP * 4 : STEP);
    if (event.key === "ArrowRight") panel.set(panel.width + step);
    else if (event.key === "ArrowLeft") panel.set(panel.width - step);
    else if (event.key === "Home") panel.set(panel.min);
    else if (event.key === "End") panel.set(panel.max);
    else if (event.key === "Enter") panel.reset();
    else return;
    event.preventDefault();
  };

  // WAI-ARIA makes a focusable separator a widget (the window splitter); the
  // two rules disabled here only know the static one.
  return (
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
    <div
      role="separator"
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0}
      aria-label={label}
      aria-orientation="vertical"
      aria-valuemin={panel.min}
      aria-valuemax={panel.max}
      aria-valuenow={panel.width}
      title="Drag or use the arrow keys to resize. Double-click or Enter restores the default."
      className={cn(
        // Above the grid's sticky cells (z-20), below dialogs (z-40).
        "absolute inset-y-0 z-30 w-1.5 cursor-col-resize touch-none",
        dragging ? "bg-accent-soft" : "hover:bg-accent-soft focus-visible:bg-accent-soft",
        className,
      )}
      style={{ left }}
      onPointerDown={onPointerDown}
      onDoubleClick={panel.reset}
      onKeyDown={onKeyDown}
    />
  );
}
