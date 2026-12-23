import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { column, fakeApi, host, machine, project } from "@/features/projects/fakeApi";
import { renderApp } from "@/test/renderApp";
import { image, imageCell } from "./testing";

const slow = { timeout: 5000 };

const options = {
  models: [
    {
      id: "tiny-sd",
      label: "Tiny SD",
      default_width: 768,
      default_height: 512,
      default_steps: 4,
      default_guidance: 0,
      hosts: ["studio"],
    },
  ],
  loras: [{ id: "ink", label: "Ink", downloaded: true, notes: null, hosts: ["studio"] }],
  schedulers: [
    { key: "default", label: "Default" },
    { key: "euler", label: "Euler" },
  ],
  errors: [],
};

const preview = { messages: [], schema: {}, missing: [], would_skip: false };

const drawing = column("c1", "portrait", {
  prompt: "A drawing of {title}",
  explain: false,
  extra: { image: { model: "tiny-sd", width: 512, height: 768 } },
});

const run = (status: string) => ({
  id: "r1",
  project_id: "p1",
  number: 1,
  status,
  models: [],
  sample_rows: 1,
  priority: 0,
  wait_reason: null,
  counts: {},
  created_at: "2026-01-01T00:00:00+00:00",
  started_at: null,
  finished_at: null,
});

const made = (items: unknown[]) => ({
  total: items.length,
  offset: 0,
  counts: { all: items.length, failed: 0, unreviewed: 0, approved: 0, rejected: 0 },
  items,
});

describe("the image settings of a column", () => {
  it("turns a text column into one that makes images, and saves with the keyboard", async () => {
    const user = userEvent.setup();
    let saved = column("c1", "portrait", { extra: { quality: { verify: {} }, note: "kept" } });
    const calls = fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 1 },
      "GET /api/projects/p1/columns": () => [saved],
      "PATCH /api/columns/c1": (call: { body: unknown }) =>
        (saved = column("c1", "portrait", call.body as Record<string, unknown>)),
      "GET /api/images/options": options,
      "POST /api/projects/p1/preview": preview,
    });
    renderApp("/projects/p1/columns");
    const panel = await screen.findByRole("region", { name: "Images" }, slow);
    expect(within(panel).queryByRole("button", { name: /Save image/ })).not.toBeInTheDocument();

    await user.click(within(panel).getByRole("checkbox", { name: /makes images/ }));
    await within(panel).findByRole("option", { name: "Tiny SD" }, slow);
    // Not without a model.
    await user.click(within(panel).getByRole("button", { name: "Save image settings" }));
    expect(within(panel).getByText("Choose the image model.")).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(0);

    await user.selectOptions(within(panel).getByRole("combobox", { name: "Image model" }), "tiny-sd");
    // The model brings its own size.
    expect(within(panel).getByRole("textbox", { name: "Width" })).toHaveValue("768");
    await user.click(within(panel).getByRole("button", { name: "Portrait 2:3" }));
    await user.selectOptions(
      within(panel).getByRole("combobox", { name: "Style preset" }),
      "Watercolor Painting",
    );
    await user.click(within(panel).getByRole("button", { name: "+ Add an add-on" }));
    await user.selectOptions(within(panel).getByRole("combobox", { name: "Name files from" }), "title");
    await user.type(within(panel).getByRole("textbox", { name: "Seed" }), "7");
    await user.keyboard("{Meta>}{Enter}{/Meta}");

    await waitFor(() => expect(within(panel).getByRole("status")).toHaveTextContent("Saved"), slow);
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.body).toEqual({
      explain: false,
      extra: {
        note: "kept",
        image: {
          model: "tiny-sd",
          negative_prompt: "photo, photorealistic, 3d render, low quality, blurry, harsh lines",
          width: 512,
          height: 768,
          steps: 30,
          guidance: 7,
          seed: 7,
          num_images: 1,
          loras: [{ id: "ink", scale: 1 }],
          scheduler: "default",
          name_from: "title",
          format: "png",
        },
      },
    });
    // The editor above agrees, and has nothing left to save.
    expect(screen.getByText("Answer: a picture (see Images below).")).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Answer type" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Save to see your changes/)).not.toBeInTheDocument();
  });

  it("tries one row of a picture-only project without asking for a chat model", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 1 },
      "GET /api/projects/p1/columns": [drawing],
      "GET /api/images/options": options,
      "POST /api/projects/p1/preview": preview,
      "POST /api/projects/p1/runs": run("queued"),
      "GET /api/runs/r1": run("finished"),
      "GET /api/images": made([
        imageCell(1, { column_id: "c1", images: [image("one", { elapsed_ms: 2000 })] }),
      ]),
    });
    const { router } = renderApp("/projects/p1/columns");
    await user.click(await screen.findByRole("button", { name: "Try row 1" }, slow));
    expect(await screen.findByRole("img", { name: "Picture 1 of row 1" }, slow)).toHaveAttribute(
      "src",
      "/api/images/one/file",
    );
    expect(screen.getByText(/Row 1 took 2\.0 s on/)).toHaveTextContent("All 3 rows");
    expect(calls.find((c) => c.method === "POST" && c.path.endsWith("/runs"))!.body).toEqual({
      models: [],
      sample_rows: 1,
      priority: 0,
    });
    // It stays on the column.
    expect(router.state.location.pathname).toBe("/projects/p1/columns");
  });

  it("says why the row has no picture", async () => {
    const user = userEvent.setup();
    fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 1 },
      "GET /api/projects/p1/columns": [drawing],
      "GET /api/images/options": options,
      "POST /api/projects/p1/preview": preview,
      "POST /api/projects/p1/runs": run("queued"),
      "GET /api/runs/r1": run("finished_with_errors"),
      "GET /api/images": made([
        imageCell(1, {
          column_id: "c1",
          status: "failed",
          error: "out of memory",
          images: [],
          shown: null,
        }),
      ]),
    });
    renderApp("/projects/p1/columns");
    await user.click(await screen.findByRole("button", { name: "Try row 1" }, slow));
    expect(await screen.findByText(/No picture: out of memory/, {}, slow)).toBeInTheDocument();
  });

  it("asks for the models of the other columns before trying a row", async () => {
    const user = userEvent.setup();
    fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 2 },
      "GET /api/projects/p1/columns": [drawing, column("c2", "kind")],
      "GET /api/images/options": options,
      "POST /api/projects/p1/preview": preview,
      "GET /api/hosts": [host("studio", [machine("studio")])],
    });
    renderApp("/projects/p1/columns");
    await user.click(await screen.findByRole("button", { name: "Try row 1…" }, slow));
    const dialog = await screen.findByRole("dialog", {}, slow);
    expect(await within(dialog).findByRole("spinbutton", { name: "Sample rows" }, slow)).toHaveValue(
      1,
    );
    expect(within(dialog).getByRole("checkbox", { name: "tiny:1b" })).toBeChecked();
  });
});

describe("starting a run", () => {
  it("asks for no chat model when every column makes images", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 1 },
      "GET /api/projects/p1/runs": [],
      "GET /api/projects/p1/columns": [drawing],
      "GET /api/hosts": [host("studio", [machine("studio", { models: ["tiny-sd"] })], { kind: "sd" })],
      "POST /api/projects/p1/runs/preview": {
        cells: 3,
        machines: [],
        unprobed_hosts: [],
        wait_reason: null,
        needs: [{ column: "portrait", role: "answer", models: ["tiny-sd"], machines: ["studio"] }],
      },
      "POST /api/projects/p1/runs": run("queued"),
    });
    renderApp("/projects/p1/runs");
    await user.click(await screen.findByRole("button", { name: "Start a run…" }, slow));
    const dialog = await screen.findByRole("dialog", {}, slow);
    expect(await within(dialog).findByText(/no chat model is needed/, {}, slow)).toBeVisible();
    expect(within(dialog).queryByRole("group", { name: "Models" })).not.toBeInTheDocument();
    expect(await within(dialog).findByText(/the image model/, {}, slow)).toHaveTextContent(
      "portrait, the image model: tiny-sd: studio",
    );
    await user.click(within(dialog).getByRole("button", { name: "Start the run" }));
    await waitFor(
      () =>
        expect(calls.find((c) => c.method === "POST" && c.path.endsWith("/runs"))?.body).toEqual({
          models: [],
          sample_rows: null,
          priority: 0,
        }),
      slow,
    );
  });
});
