import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { formatCount, formatDuration, percent } from "@/lib/format";
import { ProgressBar } from "./progress-bar";
import { ShellSlotsProvider, TopBarContent, useShellSlots } from "./shell-slots";
import { QueryState } from "./states";
import { CELL_STATUS, MACHINE_STATE, RUN_STATUS } from "./status";
import { StatusBadge } from "./status-badge";
import { DataTable } from "./table";
import { Field } from "./ui/field";
import { Input } from "./ui/input";

describe("StatusBadge", () => {
  it.each([
    ["run", RUN_STATUS],
    ["cell", CELL_STATUS],
    ["machine", MACHINE_STATE],
  ] as const)("names every %s state in words", (kind, states) => {
    for (const [status, { label }] of Object.entries(states)) {
      const { unmount } = render(<StatusBadge kind={kind} status={status} />);
      expect(screen.getByText(label)).toBeInTheDocument();
      unmount();
    }
  });

  it("keeps yellow for work in progress only (DESIGN §13)", () => {
    const yellow = [RUN_STATUS, CELL_STATUS, MACHINE_STATE].flatMap((states) =>
      Object.entries(states)
        .filter(([, { tone }]) => tone === "working")
        .map(([status]) => status),
    );
    expect(yellow.sort()).toEqual(["draft", "leased", "running", "working"]);
  });

  it("shows a state it does not know rather than hiding it", () => {
    render(<StatusBadge kind="run" status="on_hold" />);
    expect(screen.getByText("on hold")).toBeInTheDocument();
  });
});

describe("QueryState", () => {
  const view = (query: { data?: string[]; error?: unknown }) => (
    <QueryState
      query={{
        data: query.data,
        error: query.error ?? null,
        isError: query.error !== undefined,
        refetch: vi.fn(),
      }}
      isEmpty={(data) => data.length === 0}
      empty={<p>nothing yet</p>}
    >
      {(data) => <p>{data.join()}</p>}
    </QueryState>
  );

  it("shows loading, then empty, then the data", () => {
    const { rerender } = render(view({}));
    expect(screen.getByRole("status")).toHaveTextContent("Loading");
    rerender(view({ data: [] }));
    expect(screen.getByText("nothing yet")).toBeInTheDocument();
    rerender(view({ data: ["a", "b"] }));
    expect(screen.getByText("a,b")).toBeInTheDocument();
  });

  it("offers a retry after a failure", async () => {
    const refetch = vi.fn();
    render(
      <QueryState
        query={{ data: undefined, error: new Error("boom"), isError: true, refetch }}
      >
        {() => null}
      </QueryState>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("boom");
    await userEvent.setup().click(screen.getByRole("button", { name: "Try again" }));
    expect(refetch).toHaveBeenCalledOnce();
  });

  it("keeps data on screen when a refetch fails", () => {
    render(view({ data: ["a"], error: new Error("boom") }));
    expect(screen.getByText("a")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("boom");
  });
});

describe("DataTable", () => {
  const columns = [{ id: "n", header: "name", cell: (row: { n: string }) => row.n }];

  it("has a name and column headers", () => {
    render(<DataTable label="Hosts" columns={columns} rows={[{ n: "one" }]} rowKey={(r) => r.n} />);
    expect(screen.getByRole("table", { name: "Hosts" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "name" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "one" })).toBeInTheDocument();
  });

  it("shows the empty state instead of an empty table", () => {
    render(
      <DataTable label="Hosts" columns={columns} rows={[]} rowKey={(r) => r.n} empty={<p>none</p>} />,
    );
    expect(screen.getByText("none")).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
  });
});

describe("Field", () => {
  it("ties the label, hint and error to the control", () => {
    render(
      <Field label="Name" hint="Short." error="Already used.">
        {(control) => <Input {...control} />}
      </Field>,
    );
    const input = screen.getByRole("textbox", { name: "Name" });
    expect(input).toHaveAccessibleDescription("Already used. Short.");
    expect(input).toBeInvalid();
  });
});

describe("ProgressBar", () => {
  it("announces the share that is done", () => {
    render(
      <ProgressBar
        label="Run progress"
        total={30_000}
        segments={[
          { value: 18_420, tone: "ok" },
          { value: 214, tone: "attention" },
        ]}
      />,
    );
    expect(screen.getByRole("progressbar", { name: "Run progress" })).toHaveAttribute(
      "aria-valuenow",
      "61",
    );
  });
});

describe("TopBarContent", () => {
  function Bar() {
    return <div data-testid="bar" ref={useShellSlots()?.setTopBarNode} />;
  }

  it("renders into the top bar, and nowhere without a shell", () => {
    render(
      <ShellSlotsProvider>
        <Bar />
        <TopBarContent>running</TopBarContent>
      </ShellSlotsProvider>,
    );
    expect(screen.getByTestId("bar")).toHaveTextContent("running");

    render(<TopBarContent>alone</TopBarContent>);
    expect(screen.queryByText("alone")).toBeNull();
  });
});

describe("number formats", () => {
  it("never says 100% before the end", () => {
    expect(percent(29_999, 30_000)).toBe(99);
    expect(percent(30_000, 30_000)).toBe(100);
    expect(percent(0, 0)).toBe(0);
  });

  it("formats counts and durations", () => {
    expect(formatCount(18_420)).toBe("18,420");
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(42)).toBe("42 s");
    expect(formatDuration(2_280)).toBe("38 min");
    expect(formatDuration(16_920)).toBe("4 h 42 m");
    expect(formatDuration(354_240)).toBe("4.1 days");
  });
});
