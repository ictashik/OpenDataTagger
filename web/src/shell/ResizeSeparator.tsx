/**
 * Panels whose size the person chooses, side panels by width and a bottom panel
 * by height: drag the separator, or focus it and use the arrow keys;
 * double-click or Enter brings back the default. The size is remembered in the
 * browser, under one key per panel.
 *
 * `usePanelWidth` and `usePanelHeight` own the size and hand back a `style`
 * carrying it as the CSS variable `--odt-panel-<key>`. The page's grid uses the
 * variable for the panel, so the grid still does the layout.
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
/** How thick the separator is (`w-1.5`, `h-1.5`). */
const THICKNESS = 6;

interface Bounds {
  min: number;
  max: number;
  initial: number;
}

function clamp(size: number, min: number, max: number): number {
  return Math.min(Math.max(Math.round(size), min), max);
}

/** The remembered size, or null for the default. */
function read(storageKey: string): number | null {
  try {
    const size = Number(window.localStorage.getItem(storageKey) ?? NaN);
    return Number.isFinite(size) && size > 0 ? size : null;
  } catch {
    // Storage can be blocked. A chosen size then lasts until reload.
    return null;
  }
}

function write(storageKey: string, size: number | null): void {
  try {
    if (size === null) window.localStorage.removeItem(storageKey);
    else window.localStorage.setItem(storageKey, String(size));
  } catch {
    // As above.
  }
}

function onWindowResize(changed: () => void) {
  window.addEventListener("resize", changed);
  return () => window.removeEventListener("resize", changed);
}

export interface PanelSize {
  /** The width or height shown: the chosen one, kept within `min` and `max`. */
  size: number;
  min: number;
  /** The panel's own maximum, or less in a small window. */
  max: number;
  /** Inline style setting `--odt-panel-<key>`, for the page's grid. */
  style: CSSProperties;
  /** Sets the size, kept within the bounds, and remembers it. */
  set(size: number): void;
  /** Back to the default size. */
  reset(): void;
}

function usePanelSize(
  key: string,
  { min, max, initial }: Bounds,
  room: "innerWidth" | "innerHeight",
): PanelSize {
  const storageKey = PREFIX + key;
  const [chosen, setChosen] = useState(() => read(storageKey));
  const share = useSyncExternalStore(onWindowResize, () => Math.round(window[room] * SHARE));
  const limit = clamp(share, min, max);
  // A small window shrinks what is shown, not what is remembered.
  const size = clamp(chosen ?? initial, min, limit);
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
  const style = { [`--odt-panel-${key}`]: `${size}px` } as CSSProperties;
  return { size, min, max: limit, style, set, reset };
}

/**
 * A panel width the person can change, remembered in the browser. `key` names
 * the panel; each panel keeps its own stored width.
 */
export function usePanelWidth(key: string, bounds: Bounds): PanelSize {
  return usePanelSize(key, bounds, "innerWidth");
}

/** The same for the height of a panel along the bottom. */
export function usePanelHeight(key: string, bounds: Bounds): PanelSize {
  return usePanelSize(key, bounds, "innerHeight");
}

/**
 * The separator itself: a focusable `role="separator"` along the panel's edge.
 * Arrow keys move it (Shift: four times as far), Home and End go to the bounds,
 * Enter or a double-click restores the default size.
 *
 * Beside a side panel it is positioned over the page's grid, which must be
 * `relative`; in a grid of several rows, `className` names the rows it runs
 * along. For a bottom panel it goes inside the panel, which must be `relative`,
 * and lies along its top edge.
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
  panel: PanelSize;
  /** Which side of the separator the panel is on. */
  side: "left" | "right" | "bottom";
  /** The grid's column gap in pixels; the separator sits in the middle of it. */
  gap?: number;
  className?: string;
}) {
  const flat = side === "bottom";
  // Moving right widens a panel on the left and narrows one on the right;
  // moving down lowers a panel at the bottom.
  const direction = side === "left" ? 1 : -1;
  const [dragging, setDragging] = useState(false);
  // Removes the drag listeners, also when the separator goes away mid-drag.
  const stop = useRef<(() => void) | null>(null);
  useEffect(() => () => stop.current?.(), []);

  // Without a gap it sits just right of the edge, clear of the scrollbar left of it.
  const inset = gap ? (gap - THICKNESS) / 2 : 0;
  const left =
    side === "left" ? `${panel.size + inset}px` : `calc(100% - ${panel.size + gap - inset}px)`;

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
    const from = panel.size;
    const at = (where: { clientX: number; clientY: number }) =>
      flat ? where.clientY : where.clientX;
    const start = at(event);
    const pointer = event.pointerId;
    const move = (motion: globalThis.PointerEvent) => {
      if (motion.pointerId === pointer) panel.set(from + direction * (at(motion) - start));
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
    if (event.key === (flat ? "ArrowDown" : "ArrowRight")) panel.set(panel.size + step);
    else if (event.key === (flat ? "ArrowUp" : "ArrowLeft")) panel.set(panel.size - step);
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
      aria-orientation={flat ? "horizontal" : "vertical"}
      aria-valuemin={panel.min}
      aria-valuemax={panel.max}
      aria-valuenow={panel.size}
      title="Drag or use the arrow keys to resize. Double-click or Enter restores the default."
      className={cn(
        // Above the grid's sticky cells (z-20), below dialogs (z-40).
        "absolute z-30 touch-none",
        flat ? "inset-x-0 top-0 h-1.5 cursor-row-resize" : "inset-y-0 w-1.5 cursor-col-resize",
        dragging ? "bg-accent-soft" : "hover:bg-accent-soft focus-visible:bg-accent-soft",
        className,
      )}
      style={flat ? undefined : { left }}
      onPointerDown={onPointerDown}
      onDoubleClick={panel.reset}
      onKeyDown={onKeyDown}
    />
  );
}
