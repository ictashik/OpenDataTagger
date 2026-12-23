import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { EMPTY_DRAFT, toSpec } from "@/features/columns/form";
import { column, fakeApi, fakeFormData, host, machine, project, type Call } from "@/features/projects/fakeApi";
import { fakeRun } from "@/features/run/test/fakeRun";
import { renderApp } from "@/test/renderApp";
import { draftOf, lookupOf } from "./lookup";

const slow = { timeout: 5000 };

const file = (over: Record<string, unknown> = {}) => ({
  id: "f1",
  filename: "codes.csv",
  size_bytes: 2048,
  embedding_model: "embed-model",
  status: "ready",
  error: null,
  passages: 40,
  indexed: 40,
  added_at: "2026-01-01T00:00:00+00:00",
  ...over,
});

const listing = (files: unknown[], waiting: string | null = null) => ({
  files,
  passage_limit: 20000,
  waiting,
});

async function openPage(files: ReturnType<typeof file>[], waiting: string | null = null) {
  const calls = fakeApi({
    "GET /api/projects/p1": project,
    "GET /api/hosts": [host("a", [machine("a", { models: ["chat", "nomic-embed-text"] })])],
    "GET /api/projects/p1/references": listing(files, waiting),
    "POST /api/projects/p1/references": file({ status: "pending", indexed: 0 }),
    "DELETE /api/references/f1": () => new Response(null, { status: 204 }),
  });
  renderApp("/projects/p1/references");
  await screen.findByRole("form", { name: "Add a reference file" }, slow);
  return { calls, user: userEvent.setup() };
}

describe("the references screen", () => {
  it("shows each file's index, and why indexing waits", async () => {
    await openPage(
      [
        file(),
        file({ id: "f2", filename: "guide.pdf", status: "pending", indexed: 16 }),
        file({ id: "f3", filename: "notes.md", status: "failed", error: "no such model." }),
      ],
      "no allowed ollama machine can make vectors with embed-model",
    );
    const table = screen.getByRole("table", { name: "Reference files" });
    expect(table).toHaveTextContent("Ready · 40 passages");
    expect(table).toHaveTextContent("Indexing 16 of 40 passages");
    expect(table).toHaveTextContent("Failed: no such model.");
    expect(within(table).getByRole("progressbar", { name: "Index of guide.pdf" })).toHaveAttribute(
      "aria-valuenow",
      "40",
    );
    expect(screen.getByText(/Indexing is waiting: no allowed ollama machine/)).toBeInTheDocument();
    // A project has one embedding model.
    expect(screen.getByRole("combobox", { name: "Embedding model" })).toHaveValue("embed-model");
    expect(screen.getByRole("combobox", { name: "Embedding model" })).toHaveAttribute("readonly");
  });

  it("adds a file with its embedding model, and asks for both", async () => {
    const appended = fakeFormData();
    const { calls, user } = await openPage([]);
    expect(screen.getByText("No reference files yet")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add file" }));
    expect(screen.getByText("Name the model that makes the vectors.")).toBeInTheDocument();
    expect(screen.getByText("Choose a file.")).toBeInTheDocument();

    await user.type(screen.getByRole("combobox", { name: "Embedding model" }), "nomic-embed-text");
    const chosen = new File(["term,code\n"], "codes.csv");
    await user.upload(screen.getByLabelText("Reference file"), chosen);
    await user.click(screen.getByRole("button", { name: "Add file" }));

    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true), slow);
    expect(appended).toEqual([
      ["file", chosen],
      ["embedding_model", "nomic-embed-text"],
    ]);
    await waitFor(
      () => expect(screen.getByRole("button", { name: "Add file" })).toBeEnabled(),
      slow,
    );
    // The emptied form does not complain about what was just sent.
    expect(screen.queryByText("Choose a file.")).not.toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it("removes a file only once that is confirmed", async () => {
    const { calls, user } = await openPage([file()]);
    await user.click(screen.getByRole("button", { name: "Remove codes.csv" }));
    const dialog = screen.getByRole("dialog", { name: "Remove codes.csv?" });
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Remove file" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument(), slow);
    expect(calls.filter((c) => c.method === "DELETE").map((c) => c.path)).toEqual([
      "/api/references/f1",
    ]);
  });
});

async function openColumn(spec: Record<string, unknown>, files: unknown[] = [file()]) {
  let saved = [column("c1", "code", spec)];
  const calls = fakeApi({
    "GET /api/projects/p1": { ...project, column_count: 1 },
    "GET /api/projects/p1/columns": () => saved,
    "GET /api/projects/p1/references": listing(files),
    "GET /api/hosts": [],
    "POST /api/projects/p1/preview": {
      messages: [],
      schema: {},
      missing: [],
      would_skip: false,
    },
    "PATCH /api/columns/c1": (call: Call) => {
      saved = [column("c1", "code", { ...spec, ...(call.body as Record<string, unknown>) })];
      return saved[0];
    },
  });
  renderApp("/projects/p1/columns");
  const section = await screen.findByRole("region", { name: "Reference data" }, slow);
  const patched = () => calls.find((c) => c.method === "PATCH")?.body;
  return { patched, section: within(section), user: userEvent.setup() };
}

describe("the reference data column panel", () => {
  it("turns the lookup on, keeping the other extra keys", async () => {
    const { patched, section, user } = await openColumn({ extra: { note: "keep" } });
    await user.click(section.getByRole("checkbox", { name: /look things up/i }));
    const count = section.getByRole("textbox", { name: "Passages per row" });
    await user.clear(count);
    await user.type(count, "0");
    expect(section.getByText("A whole number from 1 to 100.")).toBeInTheDocument();
    expect(section.getByRole("button", { name: "Save reference data" })).toBeDisabled();
    await user.clear(count);
    await user.type(count, "5");
    expect(await section.findByRole("link", { name: "1 reference file" })).toHaveAttribute(
      "href",
      "/projects/p1/references",
    );
    await user.click(section.getByRole("button", { name: "Save reference data" }));
    await waitFor(
      () => expect(patched()).toEqual({ extra: { note: "keep", retrieval: { top_k: 5 } } }),
      slow,
    );
    expect(await section.findByText("Reference settings saved")).toBeInTheDocument();
  });

  it("turns off what v1 set, and says when there is no file", async () => {
    const { patched, section, user } = await openColumn(
      { extra: { RetrievalConfig: '{"enabled": true, "top_k": 4}' } },
      [],
    );
    expect(section.getByRole("textbox", { name: "Passages per row" })).toHaveValue("4");
    expect(await section.findByText(/a run cannot start/)).toBeInTheDocument();
    await user.click(section.getByRole("checkbox", { name: /look things up/i }));
    await user.click(section.getByRole("button", { name: "Save reference data" }));
    await waitFor(() => expect(patched()).toEqual({ extra: {} }), slow);
  });

  it("keeps the keys of retrieval it has no field for", () => {
    const extra = { retrieval: { top_k: 20, options_from: "code" } };
    expect(lookupOf({ ...draftOf(extra), topK: "10" }, extra)).toEqual({
      retrieval: { top_k: 10, options_from: "code" },
    });
  });
});

describe("the sources in the inspector", () => {
  it("lists the passages the answer was given with", async () => {
    fakeRun();
    const inner = globalThis.fetch as unknown as typeof fetch;
    vi.stubGlobal("fetch", async (request: Request) => {
      const response = await inner(request);
      if (!/^\/api\/cells\/\d+$/.test(new URL(request.url).pathname)) return response;
      const data = (await response.json()) as Record<string, unknown>;
      return Response.json({ ...data, sources: ["codes.csv — row 0", "guide.pdf p.2"] });
    });
    renderApp("/runs/r1");
    const grid = await screen.findByRole("grid", { name: "Run rows" }, slow);
    await within(grid).findByRole("columnheader", { name: /is_fruit/ }, slow);
    await userEvent.setup().keyboard("j");
    const section = await screen.findByRole("region", { name: "Sources" }, slow);
    expect(section).toHaveTextContent("[1] codes.csv — row 0");
    expect(section).toHaveTextContent("[2] guide.pdf p.2");
  });
});

describe("options from a reference column", () => {
  it("replaces the column's own list in one request, and asks for one to go back", async () => {
    const { patched, section, user } = await openColumn({
      type: "category",
      options: ["a", "b"],
      extra: { retrieval: { top_k: 3 } },
    });
    await user.type(
      section.getByRole("textbox", { name: "Take the options from a reference column" }),
      "code",
    );
    await user.click(section.getByRole("button", { name: "Save reference data" }));
    await waitFor(
      () =>
        expect(patched()).toEqual({
          extra: { retrieval: { top_k: 3, options_from: "code" } },
          options: [],
        }),
      slow,
    );
  });

  it("needs options again when the files stop giving them", async () => {
    const { patched, section, user } = await openColumn({
      type: "category",
      options: [],
      extra: { retrieval: { top_k: 3, options_from: "code" } },
    });
    await user.click(section.getByRole("checkbox", { name: /look things up/i }));
    const save = section.getByRole("button", { name: "Save reference data" });
    expect(save).toBeDisabled();
    await user.type(section.getByRole("textbox", { name: "Options of this column" }), "x\ny");
    await user.click(save);
    await waitFor(() => expect(patched()).toEqual({ extra: {}, options: ["x", "y"] }), slow);
  });

  it("saves the column's other settings with no options of its own", () => {
    const draft = { ...EMPTY_DRAFT, name: "code", prompt: "p", type: "category" as const };
    expect(toSpec(draft).errors.options).toBeTruthy();
    expect(toSpec(draft, true).spec).toMatchObject({ options: [] });
  });
});
