import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fakeApi, column, project } from "@/features/projects/fakeApi";
import { fakeTrust } from "@/features/gold/fakeTrust";
import { fakeRun } from "@/features/run/test/fakeRun";
import { renderApp } from "@/test/renderApp";
import { setViewport } from "@/test/viewport";
import { ResizeSeparator, usePanelHeight, usePanelWidth } from "./ResizeSeparator";

const slow = { timeout: 5000 };
const KEY = "odt.panel.demo";

/** jsdom's window stays 1024 wide unless told otherwise. */
function windowWidth(width: number) {
  vi.stubGlobal("innerWidth", width);
  act(() => void window.dispatchEvent(new Event("resize")));
}

beforeEach(() => windowWidth(1440));

function Demo({ side = "left" }: { side?: "left" | "right" }) {
  const panel = usePanelWidth("demo", { min: 100, max: 400, initial: 200 });
  return (
    <div className="relative" style={panel.style} data-testid="grid">
      <ResizeSeparator label="Demo" panel={panel} side={side} />
    </div>
  );
}

const separator = (name = "Demo") => screen.getByRole("separator", { name });
const width = (name?: string) => Number(separator(name).getAttribute("aria-valuenow"));
const variable = () => screen.getByTestId("grid").style.getPropertyValue("--odt-panel-demo");

function drag(from: number, ...to: number[]) {
  fireEvent.pointerDown(separator(), { button: 0, pointerId: 1, clientX: from });
  for (const clientX of to) fireEvent.pointerMove(window, { pointerId: 1, clientX });
}
const release = () => fireEvent.pointerUp(window, { pointerId: 1 });

describe("dragging a separator", () => {
  it("widens the panel on its left and stops at the bounds", () => {
    render(<Demo />);
    drag(200, 250);
    expect(width()).toBe(250);
    expect(variable()).toBe("250px");
    fireEvent.pointerMove(window, { pointerId: 1, clientX: 900 });
    expect(width()).toBe(400);
    fireEvent.pointerMove(window, { pointerId: 1, clientX: 0 });
    expect(width()).toBe(100);
    release();
  });

  it("widens a panel on its right when moved left", () => {
    render(<Demo side="right" />);
    drag(500, 440);
    expect(width()).toBe(260);
    release();
  });

  it("stops following the pointer once it is released", () => {
    render(<Demo />);
    drag(200, 220);
    release();
    fireEvent.pointerMove(window, { pointerId: 1, clientX: 300 });
    expect(width()).toBe(220);
  });

  it("selects no text while dragging, and lets it be selected again after", () => {
    render(<Demo />);
    drag(200, 220);
    expect(fireEvent(document.body, new Event("selectstart", { bubbles: true, cancelable: true })))
      .toBe(false);
    release();
    expect(fireEvent(document.body, new Event("selectstart", { bubbles: true, cancelable: true })))
      .toBe(true);
  });

  it("ignores other buttons and other pointers", () => {
    render(<Demo />);
    fireEvent.pointerDown(separator(), { button: 2, pointerId: 1, clientX: 200 });
    fireEvent.pointerMove(window, { pointerId: 1, clientX: 300 });
    expect(width()).toBe(200);
    drag(200);
    fireEvent.pointerMove(window, { pointerId: 2, clientX: 300 });
    expect(width()).toBe(200);
    release();
  });
});

function Below() {
  const panel = usePanelHeight("demo", { min: 40, max: 400, initial: 100 });
  return (
    <div className="relative" style={panel.style} data-testid="grid">
      <ResizeSeparator label="Demo" panel={panel} side="bottom" />
    </div>
  );
}

describe("a panel along the bottom", () => {
  it("grows when its separator is dragged up, and remembers the height", () => {
    render(<Below />);
    fireEvent.pointerDown(separator(), { button: 0, pointerId: 1, clientX: 0, clientY: 500 });
    fireEvent.pointerMove(window, { pointerId: 1, clientX: 90, clientY: 450 });
    expect(width()).toBe(150);
    expect(variable()).toBe("150px");
    release();
    expect(window.localStorage.getItem(KEY)).toBe("150");
  });

  it("moves with the up and down arrows", async () => {
    const user = userEvent.setup();
    render(<Below />);
    await user.tab();
    expect(separator()).toHaveAttribute("aria-orientation", "horizontal");
    await user.keyboard("{ArrowUp}");
    expect(width()).toBe(108);
    await user.keyboard("{ArrowDown}{ArrowDown}");
    expect(width()).toBe(92);
    await user.keyboard("{ArrowRight}");
    expect(width()).toBe(92);
    await user.keyboard("{Enter}");
    expect(width()).toBe(100);
  });
});

describe("the separator by keyboard", () => {
  it("is focusable, says its range, and moves with the arrows, Home and End", async () => {
    const user = userEvent.setup();
    render(<Demo />);
    await user.tab();
    expect(separator()).toHaveFocus();
    expect(separator()).toHaveAttribute("aria-orientation", "vertical");
    expect(separator()).toHaveAttribute("aria-valuemin", "100");
    expect(separator()).toHaveAttribute("aria-valuemax", "400");
    await user.keyboard("{ArrowRight}");
    expect(width()).toBe(208);
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    expect(width()).toBe(240);
    await user.keyboard("{ArrowLeft}");
    expect(width()).toBe(232);
    await user.keyboard("{End}");
    expect(width()).toBe(400);
    await user.keyboard("{Home}");
    expect(width()).toBe(100);
    await user.keyboard("{Enter}");
    expect(width()).toBe(200);
  });

  it("moves the other way for a panel on the right", async () => {
    const user = userEvent.setup();
    render(<Demo side="right" />);
    await user.tab();
    await user.keyboard("{ArrowLeft}");
    expect(width()).toBe(208);
  });

  it("leaves modified arrows to the browser", () => {
    render(<Demo />);
    for (const modifier of ["altKey", "ctrlKey", "metaKey"])
      expect(fireEvent.keyDown(separator(), { key: "ArrowLeft", [modifier]: true })).toBe(true);
    expect(width()).toBe(200);
    // A handled arrow is prevented, so no screen shortcut acts on it too.
    expect(fireEvent.keyDown(separator(), { key: "ArrowLeft" })).toBe(false);
  });
});

describe("a remembered width", () => {
  it("survives a reload, after a drag and after a key", () => {
    const first = render(<Demo />);
    drag(200, 260);
    release();
    first.unmount();
    const second = render(<Demo />);
    expect(width()).toBe(260);
    fireEvent.keyDown(separator(), { key: "ArrowRight" });
    second.unmount();
    render(<Demo />);
    expect(width()).toBe(268);
  });

  it("is forgotten on a double-click, which restores the default", async () => {
    window.localStorage.setItem(KEY, "320");
    const user = userEvent.setup();
    render(<Demo />);
    expect(width()).toBe(320);
    await user.dblClick(separator());
    expect(width()).toBe(200);
    expect(window.localStorage.getItem(KEY)).toBeNull();
  });

  it.each([
    ["not a number", 200],
    ["", 200],
    ["-40", 200],
    ["5", 100],
    ["100000", 400],
  ])("reads a stored %j as %i", (stored, shown) => {
    window.localStorage.setItem(KEY, stored);
    render(<Demo />);
    expect(width()).toBe(shown);
  });

  it("is not needed: a browser that blocks storage still resizes", () => {
    const blocked = () => {
      throw new DOMException("blocked", "SecurityError");
    };
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(blocked);
    render(<Demo />);
    fireEvent.keyDown(separator(), { key: "ArrowRight" });
    expect(width()).toBe(208);
    fireEvent.keyDown(separator(), { key: "Enter" });
    expect(width()).toBe(200);
  });

  it("is capped in a narrow window without being lost", () => {
    window.localStorage.setItem(KEY, "380");
    windowWidth(800);
    render(<Demo />);
    expect(width()).toBe(320);
    expect(separator()).toHaveAttribute("aria-valuemax", "320");
    windowWidth(1440);
    expect(width()).toBe(380);
  });
});

describe("the screens' panels", () => {
  const stored = (key: string) => window.localStorage.getItem(`odt.panel.${key}`);

  /** Focuses a screen's separator, moves it once and returns its grid. */
  async function widen(name: string, key: "{ArrowLeft}" | "{ArrowRight}") {
    const user = userEvent.setup();
    const handle = await screen.findByRole("separator", { name }, slow);
    handle.focus();
    await user.keyboard(key);
    return handle.parentElement!;
  }

  it("has the navigation rail and the run inspector, and keeps them over a reload", async () => {
    fakeRun();
    const first = renderApp("/runs/r1");
    expect(await screen.findByRole("separator", { name: "Run inspector" }, slow)).toHaveAttribute(
      "aria-valuenow",
      "272",
    );
    const run = await widen("Run inspector", "{ArrowLeft}");
    expect(run.style.getPropertyValue("--odt-panel-run-inspector")).toBe("280px");
    const shell = await widen("Navigation rail", "{ArrowRight}");
    expect(shell.style.getPropertyValue("--odt-panel-rail")).toBe("120px");
    first.unmount();

    fakeRun();
    renderApp("/runs/r1");
    expect(await screen.findByRole("separator", { name: "Run inspector" }, slow)).toHaveAttribute(
      "aria-valuenow",
      "280",
    );
    expect(width("Navigation rail")).toBe(120);
  });

  it("has the review queue", async () => {
    fakeRun();
    renderApp("/projects/p1/review");
    const grid = await widen("Queue list", "{ArrowRight}");
    expect(grid.style.getPropertyValue("--odt-panel-review-queue")).toBe("268px");
    expect(stored("review-queue")).toBe("268");
  });

  it("has the column list", async () => {
    fakeApi({
      "GET /api/projects/p1": project,
      "GET /api/projects/p1/columns": [column("c1", "topic")],
    });
    renderApp("/projects/p1/columns");
    const grid = await widen("Column list", "{ArrowRight}");
    expect(grid.style.getPropertyValue("--odt-panel-columns")).toBe("216px");
    expect(stored("columns")).toBe("216");
  });

  it("has the labelled rows, whose arrows do not also change the row", async () => {
    fakeTrust();
    renderApp("/projects/p1/gold");
    await screen.findByRole("region", { name: "Row 1" }, slow);
    const grid = await widen("Labelled rows", "{ArrowLeft}");
    expect(grid.style.getPropertyValue("--odt-panel-gold-labels")).toBe("232px");
    await widen("Labelled rows", "{ArrowRight}");
    expect(screen.getByRole("region", { name: "Row 1" })).toBeInTheDocument();
  });

  it("has no separators on a phone", async () => {
    setViewport(390);
    fakeRun();
    renderApp("/runs/r1");
    expect(await screen.findByText(/cells/, undefined, slow)).toBeInTheDocument();
    expect(screen.queryByRole("separator")).not.toBeInTheDocument();
  });
});
