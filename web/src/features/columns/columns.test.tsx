import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { column, fakeApi, project } from "@/features/projects/fakeApi";
import { renderApp } from "@/test/renderApp";
import { draftFrom, EMPTY_DRAFT, toSpec } from "./form";

const preview = {
  messages: [{ role: "user", content: "Record: exactly this" }],
  schema: { type: "object" },
  missing: [],
  would_skip: false,
};

describe("toSpec", () => {
  it("round-trips a saved column", () => {
    const spec = column("c1", "kind", {
      type: "category",
      options: ["a", "b"],
      context: [],
      condition: { field: "title", op: "contains", value: "x", default: "-", send_context: true },
      max_tokens: 50,
    }).spec;
    const sent: Partial<typeof spec> = { ...spec };
    delete sent.extra;
    expect(toSpec(draftFrom(spec as never)).spec).toEqual(sent);
  });

  it("refuses what the server would", () => {
    expect(Object.keys(toSpec(EMPTY_DRAFT).errors)).toEqual(["name", "prompt"]);
    const filled = { ...EMPTY_DRAFT, name: "n", prompt: "p" };
    expect(toSpec({ ...filled, type: "category" }).errors.options).toBeTruthy();
    expect(toSpec({ ...filled, type: "number", minimum: "3", maximum: "1" }).errors.maximum).toBeTruthy();
    expect(toSpec({ ...filled, type: "json", jsonSchema: "[1]" }).errors.jsonSchema).toBeTruthy();
    expect(toSpec({ ...filled, temperature: "3" }).errors.temperature).toBeTruthy();
    expect(toSpec({ ...filled, answerLimit: "1.5" }).errors.answerLimit).toBeTruthy();
    expect(toSpec({ ...filled, conditionOn: true }).errors.field).toBeTruthy();
  });

  it("drops settings of another answer type", () => {
    const draft = { ...EMPTY_DRAFT, name: "n", prompt: "p", options: "a", minimum: "1" };
    expect(toSpec(draft).spec).toMatchObject({ options: [], minimum: null, json_schema: null });
  });
});

describe("the column editor", () => {
  it("adds a column, then shows the exact messages for it", async () => {
    const user = userEvent.setup();
    const saved: unknown[] = [];
    const calls = fakeApi({
      "GET /api/projects/p1": project,
      "GET /api/projects/p1/columns": () => saved,
      "POST /api/projects/p1/columns": () => {
        saved.push(column("c1", "animal"));
        return saved[0];
      },
      "POST /api/projects/p1/preview": preview,
    });
    renderApp("/projects/p1/columns");
    await user.type(await screen.findByRole("textbox", { name: "Name" }), "animal");
    await user.click(screen.getByRole("button", { name: "{title}" }));
    await user.click(screen.getByRole("button", { name: "Add column" }));
    expect(await screen.findByText("Record: exactly this")).toBeInTheDocument();
    expect(calls.find((c) => c.path.endsWith("/columns") && c.method === "POST")?.body).toMatchObject({
      name: "animal",
      prompt: "{title}",
      type: "text",
      context: null,
      condition: null,
    });
    expect(calls.find((c) => c.path.endsWith("/preview"))?.body).toEqual({
      column_id: "c1",
      row_idx: 0,
    });
  });

  it("asks before dropping unsaved changes, and saves with the keyboard", async () => {
    const user = userEvent.setup();
    let one = column("c1", "one");
    const calls = fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 2 },
      "GET /api/projects/p1/columns": () => [one, column("c2", "two")],
      "PATCH /api/columns/c1": () => (one = column("c1", "one", { prompt: "Say one!" })),
      "POST /api/projects/p1/preview": preview,
    });
    const { router } = renderApp("/projects/p1/columns");
    const prompt = await screen.findByRole("textbox", { name: "Prompt" });
    await user.type(prompt, "!");
    expect(screen.getByText(/Save to see your changes/)).toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Output columns" });
    await user.click(within(list).getByRole("button", { name: /^two/ }));
    const dialog = screen.getByRole("dialog", { name: "Discard unsaved changes?" });
    await user.click(within(dialog).getByRole("button", { name: "Keep editing" }));
    expect(router.state.location.search).toBe("?column=c1");

    prompt.focus();
    await user.keyboard("{Meta>}{Enter}{/Meta}");
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "PATCH")?.body).toMatchObject({ prompt: "Say one!" });
  });

  it("removes a column by archiving it, and can undo that", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 1 },
      "GET /api/projects/p1/columns": [column("c1", "one")],
      "PATCH /api/columns/c1": column("c1", "one"),
      "POST /api/projects/p1/preview": preview,
    });
    renderApp("/projects/p1/columns");
    await user.click(await screen.findByRole("button", { name: "Remove…" }));
    await user.click(screen.getByRole("button", { name: "Remove column" }));
    await user.click(await screen.findByRole("button", { name: "Undo" }));
    await waitFor(() =>
      expect(calls.filter((c) => c.method === "PATCH").map((c) => c.body)).toEqual([
        { archived: true },
        { archived: false, position: 0 },
      ]),
    );
  });
});
