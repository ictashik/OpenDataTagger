import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { column, fakeApi, host, machine, project, type Call } from "@/features/projects/fakeApi";
import { renderApp } from "@/test/renderApp";

const slow = { timeout: 5000 };

const preview = {
  messages: [{ role: "user", content: "Record: exactly this" }],
  schema: { type: "object" },
  missing: [],
  would_skip: false,
};

/**
 * The columns screen with one saved column. The PATCH answers with whatever
 * `extra` it is sent, as the server does.
 */
async function openColumn(spec: Record<string, unknown> = {}) {
  let saved = [column("c1", "kind", spec)];
  const calls = fakeApi({
    "GET /api/projects/p1": { ...project, column_count: 1 },
    "GET /api/projects/p1/columns": () => saved,
    "GET /api/hosts": [host("a", [machine("a")])],
    "POST /api/projects/p1/preview": preview,
    "PATCH /api/columns/c1": (call: Call) => {
      const body = call.body as { extra?: Record<string, unknown> } | undefined;
      saved = [column("c1", "kind", { ...spec, extra: body?.extra ?? {} })];
      return saved[0];
    },
  });
  renderApp("/projects/p1/columns");
  // The page loads its project and columns first.
  await screen.findByRole("radio", { name: /one call/i }, slow);
  const user = userEvent.setup();
  return { calls, user };
}

const patched = (calls: ReturnType<typeof fakeApi>) =>
  calls.find((c) => c.method === "PATCH")?.body;

describe("the quality column panel", () => {
  it("round-trips a cascade through PATCH, keeping the other extra keys", async () => {
    const { calls, user } = await openColumn({ extra: { note: "keep" } });
    await user.click(screen.getByRole("radio", { name: /cascade/i }));
    await user.type(screen.getByRole("textbox", { name: "Escalate to" }), "big, small");
    // The hint names the model tags the fleet knows.
    expect(screen.getByText(/The fleet knows: tiny:1b\./)).toBeInTheDocument();
    expect(screen.getByText(/Up to 2 calls for one cell/)).toBeInTheDocument();
    expect(screen.getByText("Unsaved quality changes")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save quality" }));
    await waitFor(
      () =>
        expect(patched(calls)).toEqual({
          extra: { note: "keep", quality: { cascade: { to: ["big", "small"], values: [], not_sure: false } } },
        }),
      slow,
    );
    expect(await screen.findByText("Quality saved", undefined, slow)).toBeInTheDocument();
    // The screen shows the saved column: the draft is the server's copy now.
    expect(screen.getByRole("textbox", { name: "Escalate to" })).toHaveValue("big, small");
  });

  it("offers to check each item of a list answer, and says what that costs", async () => {
    const { calls, user } = await openColumn({ type: "json", json_schema: { type: "array" } });
    await user.click(screen.getByRole("radio", { name: /verify/i }));
    await user.type(screen.getByRole("textbox", { name: "Checked by" }), "big");
    await user.click(screen.getByRole("checkbox", { name: /each item of the list/i }));
    expect(screen.getByText(/then one for each item of the list/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save quality" }));
    await waitFor(
      () =>
        expect(patched(calls)).toEqual({
          extra: { quality: { verify: { by: ["big"], items: true } } },
        }),
      slow,
    );
  });

  it("offers no item checks for an answer that is no list", async () => {
    const { user } = await openColumn();
    await user.click(screen.getByRole("radio", { name: /verify/i }));
    expect(screen.queryByRole("checkbox", { name: /each item of the list/i })).toBeNull();
  });

  it("sends the first answers of a bool column, and only there", async () => {
    const { calls, user } = await openColumn({ type: "bool" });
    await user.click(screen.getByRole("radio", { name: /cascade/i }));
    const group = screen.getByRole("group", { name: "First answers handed on" });
    await user.click(within(group).getByRole("checkbox", { name: "no" }));
    await user.type(screen.getByRole("textbox", { name: "Escalate to" }), "big");
    await user.click(screen.getByRole("button", { name: "Save quality" }));
    await waitFor(
      () =>
        expect(patched(calls)).toEqual({
          extra: { quality: { cascade: { to: ["big"], values: ["no"], not_sure: false } } },
        }),
      slow,
    );
  });

  it("round-trips a consensus, and sends the extra without the key when it is removed", async () => {
    const { calls, user } = await openColumn({
      extra: { quality: { consensus: { voters: ["big", "same"], min_agree: 2 } }, note: "keep" },
    });
    expect(screen.getByRole("textbox", { name: "Voters" })).toHaveValue("big, same");
    expect(screen.getByRole("textbox", { name: "How many must agree" })).toHaveValue("2");
    expect(screen.getByText(/Up to 3 calls for one cell/)).toBeInTheDocument();
    expect(screen.getByText(/"same" asks the run's model once more/)).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /one call/i }));
    await user.click(screen.getByRole("button", { name: "Save quality" }));
    await waitFor(() => expect(patched(calls)).toEqual({ extra: { note: "keep" } }), slow);
  });

  it("round-trips a verify", async () => {
    const { calls, user } = await openColumn();
    await user.click(screen.getByRole("radio", { name: /verify/i }));
    await user.type(screen.getByRole("textbox", { name: "Checked by" }), "checker");
    expect(screen.getByText(/Up to 2 calls for one cell/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save quality" }));
    await waitFor(
      () => expect(patched(calls)).toEqual({ extra: { quality: { verify: { by: ["checker"] } } } }),
      slow,
    );
  });

  it("sends the checker's own thinking and token limit, whatever the column thinks", async () => {
    const { calls, user } = await openColumn({ think: "off" });
    await user.click(screen.getByRole("radio", { name: /verify/i }));
    await user.type(screen.getByRole("textbox", { name: "Checked by" }), "checker");
    const thinking = within(screen.getByRole("region", { name: "Quality" })).getByRole("combobox", {
      name: "Checker's thinking",
    });
    expect(thinking).toHaveValue("low");
    await user.selectOptions(thinking, "medium");
    await user.type(screen.getByRole("textbox", { name: "Checker's max tokens" }), "2048");
    await user.click(screen.getByRole("button", { name: "Save quality" }));
    await waitFor(
      () =>
        expect(patched(calls)).toEqual({
          extra: { quality: { verify: { by: ["checker"], think: "medium", max_tokens: 2048 } } },
        }),
      slow,
    );
    expect(await screen.findByText("Quality saved", undefined, slow)).toBeInTheDocument();
    expect(thinking).toHaveValue("medium");
  });

  it("shows the server's refusal and keeps the user's edits", async () => {
    const user = userEvent.setup();
    fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 1 },
      "GET /api/projects/p1/columns": [column("c1", "kind")],
      "GET /api/hosts": [],
      "POST /api/projects/p1/preview": preview,
      "PATCH /api/columns/c1": Response.json(
        { detail: "quality.consensus.voters: must be a list of model tags, at least one" },
        { status: 422 },
      ),
    });
    renderApp("/projects/p1/columns");
    await screen.findByRole("radio", { name: /one call/i }, slow);
    await user.click(screen.getByRole("radio", { name: /consensus/i }));
    await user.click(screen.getByRole("button", { name: "Save quality" }));
    // The gold panel beside it shows its own error here (no fake for its
    // labels), so the refusal is looked for within this panel only.
    const section = screen.getByRole("region", { name: "Quality" });
    expect(await within(section).findByRole("alert", undefined, slow)).toHaveTextContent(
      "quality.consensus.voters: must be a list of model tags, at least one",
    );
    // The edits are kept: the mode is still chosen, the changes are still unsaved.
    expect(screen.getByRole("radio", { name: /consensus/i })).toBeChecked();
    expect(screen.getByText("Unsaved quality changes")).toBeInTheDocument();
  });

  it("warns for an unservable shape without blocking the save", async () => {
    const { calls, user } = await openColumn();
    await user.click(screen.getByRole("radio", { name: /consensus/i }));
    expect(screen.getByText(/cannot be counted/)).toBeInTheDocument();
    expect(screen.getByText(/Consensus needs at least one voter\./)).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "First answers handed on" })).toBeNull();
    // A text column's consensus is refused by the server; the panel does not stop it.
    await user.click(screen.getByRole("button", { name: "Save quality" }));
    await waitFor(() => expect(patched(calls)).toBeTruthy(), slow);
  });

  it("says which quality settings it does not know", async () => {
    await openColumn({ extra: { quality: { ensemble: {} } } });
    expect(
      screen.getByText(/quality settings this screen does not know/),
    ).toBeInTheDocument();
    // An unknown shape reads as no mode, and saving would replace it.
    expect(screen.getByRole("radio", { name: /one call/i })).toBeChecked();
  });
});