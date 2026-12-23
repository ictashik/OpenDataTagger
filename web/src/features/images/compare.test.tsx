/** Comparing image models in the Arena, and no gold for pictures. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { column, fakeApi, host, machine, project } from "@/features/projects/fakeApi";
import { renderApp } from "@/test/renderApp";
import { fileOf } from "./testing";

const slow = { timeout: 5000 };

const model = (id: string) => ({
  id,
  label: id,
  default_width: 512,
  default_height: 512,
  default_steps: 30,
  default_guidance: 7.5,
  hosts: ["studio"],
});

const options = {
  models: Array.from({ length: 8 }, (_, i) => model(`draws-${i + 1}`)),
  loras: [],
  schedulers: [],
  errors: [],
};

const drawing = column("c2", "portrait", {
  prompt: "A drawing of {title}",
  explain: false,
  extra: { image: { model: "draws-2" } },
});

const node = (name: string, fields: Record<string, unknown> = {}) => ({
  name,
  image: false,
  context: ["title"],
  condition: null,
  ...fields,
});

const contender = (name: string, run: string) => ({
  label: name,
  run_id: run,
  models: [],
  image_model: name,
  column_version_id: "c2-v1",
  version: 1,
  status: "finished",
  wait_reason: null,
  total: 1,
  done: 1,
  failed: 0,
  answered: 1,
  flagged: 0,
  seconds_per_cell: 2,
  tokens_per_cell: null,
  projected_seconds: 6,
  human: null,
  agent: null,
});

const report = {
  id: "a1",
  project_id: "p1",
  column_id: "c2",
  column: "portrait",
  type: "text",
  options: [],
  dataset_id: "d1",
  dataset_rows: 3,
  rows: 1,
  human_gold: 0,
  agent_gold: 0,
  comparison: true,
  finished: true,
  created_at: "2026-01-01T00:00:00+00:00",
  contenders: [contender("draws-2", "r1"), contender("draws-1", "r2")],
};

const answer = (run: string, label: string, id: string) => ({
  run_id: run,
  label,
  cell_id: run === "r1" ? 1 : 2,
  status: "done",
  value: fileOf(id),
  explanation: null,
  flag: null,
  correct: null,
});

const rows = {
  total: 1,
  rows: [
    {
      row: 0,
      data: { title: "heron" },
      gold: null,
      source: null,
      differs: false,
      answers: [answer("r1", "draws-2", "left"), answer("r2", "draws-1", "right")],
    },
  ],
};

function server(columns: unknown[], graph: unknown[]) {
  return fakeApi({
    "GET /api/projects/p1": { ...project, column_count: columns.length },
    "GET /api/projects/p1/columns": columns,
    "GET /api/projects/p1/graph": { inputs: ["title"], default_inputs: ["title"], columns: graph },
    "GET /api/projects/p1/arenas": [],
    "GET /api/hosts": [
      host("studio", [machine("studio", { models: ["draws-1"] })], { kind: "sd" }),
      host("desk", [machine("desk", { models: ["tiny:1b", "big:7b"] })]),
    ],
    "GET /api/images/options": options,
    "POST /api/projects/p1/arenas": report,
    "GET /api/projects/p1/gold": {
      dataset_id: "d1",
      rows: 3,
      labels: [],
      human: 0,
      agent: 0,
      arena: null,
    },
    "GET /api/arenas/a1": report,
    "GET /api/arenas/a1/rows": rows,
  });
}

const sent = (calls: ReturnType<typeof server>) =>
  calls.find((c) => c.method === "POST" && c.path.endsWith("/arenas"))?.body;

async function openArena() {
  const user = userEvent.setup();
  renderApp("/projects/p1/arena");
  const form = await screen.findByRole("form", { name: "New comparison" }, slow);
  const box = (name: string) => within(form).getByRole("checkbox", { name });
  const startButton = () => within(form).getByRole("button", { name: "Start the comparison" });
  return { user, form, box, startButton };
}

describe("comparing image models", () => {
  it("picks up to six models and some rows, then shows the pictures side by side", async () => {
    const calls = server([drawing], [node("portrait", { image: true })]);
    const { user, form, box, startButton } = await openArena();
    // The column's own model first, and one other.
    expect(box("draws-2")).toBeChecked();
    expect(box("draws-1")).toBeChecked();
    expect(box("draws-3")).not.toBeChecked();
    expect(within(form).queryByRole("combobox", { name: /Chat model/ })).not.toBeInTheDocument();
    for (const name of ["draws-3", "draws-4", "draws-5", "draws-6"]) await user.click(box(name));
    expect(box("draws-7")).toBeDisabled();
    for (const name of ["draws-3", "draws-4", "draws-5", "draws-6"]) await user.click(box(name));
    const count = within(form).getByRole("spinbutton", { name: "Rows to compare" });
    expect(count).toHaveValue(3);
    await user.clear(count);
    expect(startButton()).toBeDisabled();
    await user.type(count, "1");
    expect(form).toHaveTextContent("2 models on 1 row: 2 pictures");
    await user.type(count, "{Enter}");

    const table = await screen.findByRole("table", { name: "Answers by row" }, slow);
    expect(sent(calls)).toEqual({
      column_id: "c2",
      contenders: [
        { image_model: "draws-2", models: [] },
        { image_model: "draws-1", models: [] },
      ],
      rows: 1,
    });
    // Looking at the column or comparing wrote nothing to it.
    expect(calls.filter((c) => c.method === "PATCH")).toEqual([]);
    expect(within(table).getByRole("img", { name: "Row 1, draws-2" })).toHaveAttribute(
      "src",
      "/api/images/left/file",
    );
    expect(within(table).getByRole("img", { name: "Row 1, draws-1" })).toBeInTheDocument();
    expect(table).not.toHaveTextContent("files/");
    expect(table).not.toHaveTextContent("differs");

    await user.click(within(table).getByRole("button", { name: "1" }));
    const large = within(table).getByRole("img", { name: "Row 1, draws-2, large" });
    expect(large).toBeInTheDocument();

    const scores = screen.getByRole("table", { name: "Contenders" });
    expect(within(scores).getByRole("columnheader", { name: "Image model" })).toBeInTheDocument();
    expect(scores).not.toHaveTextContent("tokens");
    expect(screen.queryByRole("button", { name: "Use this model" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Label rows" })).not.toBeInTheDocument();
    expect(screen.getByText(/Pictures are not scored/)).toBeInTheDocument();
  });

  it("asks for a chat model when the column reads one a chat model fills", async () => {
    const summary = column("c1", "summary");
    const calls = server(
      [summary, drawing],
      [node("summary"), node("portrait", { image: true, context: ["title", "summary"] })],
    );
    const { user, form } = await openArena();
    // From the text column, which is compared by chat models, to the picture.
    await user.selectOptions(within(form).getByRole("combobox", { name: "Column" }), "portrait");
    const next = await screen.findByRole("combobox", { name: /Chat model/ }, slow);
    expect(screen.getByText(/summary: each contender fills them again/)).toBeInTheDocument();
    await user.selectOptions(next, "big:7b");
    await user.click(
      within(screen.getByRole("form", { name: "New comparison" })).getByRole("button", {
        name: "Start the comparison",
      }),
    );
    await waitFor(
      () =>
        expect(sent(calls)).toMatchObject({
          column_id: "c2",
          contenders: [
            { image_model: "draws-2", models: ["big:7b"] },
            { image_model: "draws-1", models: ["big:7b"] },
          ],
          rows: 3,
        }),
      slow,
    );
  });
});

describe("gold", () => {
  it("leaves image columns out of the picker", async () => {
    fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 2 },
      "GET /api/projects/p1/columns": [drawing, column("c1", "summary")],
      "GET /api/projects/p1/gold": {
        dataset_id: "d1",
        rows: 3,
        labels: [],
        human: 0,
        agent: 0,
        arena: null,
      },
    });
    renderApp("/projects/p1/gold?column=c2");
    const picker = await screen.findByRole("combobox", { name: "Column" }, slow);
    expect(within(picker).getAllByRole("option").map((o) => o.textContent)).toEqual(["summary"]);
  });

  it("says why there is nothing to label when every column makes pictures", async () => {
    fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 1 },
      "GET /api/projects/p1/columns": [drawing],
    });
    renderApp("/projects/p1/gold");
    expect(await screen.findByText("Pictures are not labelled", {}, slow)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Compare image models/ })).toHaveAttribute(
      "href",
      "/projects/p1/arena",
    );
  });
});
