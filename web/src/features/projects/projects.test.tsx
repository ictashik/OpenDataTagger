import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderApp } from "@/test/renderApp";
import { fakeApi, fakeFormData, host, machine, project, type Call } from "./fakeApi";
import { assessMachines, knownModels } from "./machines";
import type { Host } from "./data";

const file = () => new File(["title\na\n"], "field notes.csv", { type: "text/csv" });

describe("projects", () => {
  it("shows the live state of the latest run", async () => {
    const counts = { total: 20, done: 4, skipped: 1, failed: 2, pending: 13 };
    fakeApi({
      "GET /api/projects": [
        { ...project, run_count: 1, latest_run: { id: "r1", number: 1, status: "running", wait_reason: null } },
      ],
      "GET /api/status": {
        engine_running: true,
        runs: [{ id: "r1", number: 1, status: "running", wait_reason: null, counts, eta_seconds: 60 }],
      },
    });
    renderApp("/projects");
    expect(await screen.findByText("5 of 20 (25%)")).toBeInTheDocument();
    expect(screen.getByText("2 failed")).toBeInTheDocument();
    expect(screen.getByText("running")).toBeInTheDocument();
  });

  const names = () =>
    within(screen.getByRole("table", { name: "Projects" }))
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getAllByRole("cell")[0].textContent);

  /** Three projects: one finished, one never run, one with an old run still going. */
  function threeProjects() {
    const latest = (id: string, number: number, status: string) => ({
      run_count: number,
      latest_run: { id, number, status, wait_reason: null },
    });
    const counts = { total: 10, done: 10, skipped: 0, failed: 0, pending: 0 };
    const live = (id: string, project_id: string, number: number, status: string, done = 10) => ({
      id,
      project_id,
      number,
      status,
      wait_reason: null,
      counts: { ...counts, done, pending: 10 - done },
      eta_seconds: null,
    });
    fakeApi({
      "GET /api/projects": [
        { ...project, id: "a", name: "apples", column_count: 3, ...latest("a1", 1, "finished") },
        { ...project, id: "b", name: "bananas", column_count: 1, dataset: null },
        { ...project, id: "c", name: "cherries", column_count: 2, ...latest("c2", 2, "finished") },
      ],
      "GET /api/status": {
        engine_running: true,
        runs: [
          live("a1", "a", 1, "finished"),
          live("c1", "c", 1, "running", 4),
          live("c2", "c", 2, "finished"),
        ],
      },
    });
    renderApp("/projects");
  }

  it("shows the tokens of each project over all its runs, a dash where none is known", async () => {
    const user = userEvent.setup();
    fakeApi({
      "GET /api/projects": [
        { ...project, id: "a", name: "apples" },
        { ...project, id: "b", name: "bananas" },
      ],
      "GET /api/status": { engine_running: true, runs: [] },
      "GET /api/projects/usage": [
        { project_id: "b", prompt_tokens: 178_807_363, completion_tokens: 950 },
      ],
    });
    renderApp("/projects");
    expect(await screen.findByText("178.8M")).toHaveAttribute("title", "178,807,363 tokens");
    expect(screen.getByText("950")).toBeInTheDocument();
    const apples = screen.getByRole("row", { name: /apples/ });
    expect(within(apples).getAllByRole("cell").slice(3, 5).map((c) => c.textContent)).toEqual([
      "—",
      "—",
    ]);
    await user.click(screen.getByRole("button", { name: "Tokens in" }));
    expect(names()).toEqual(["bananas", "apples"]);
  });

  it("puts what is running on top, and shows a finished run without its progress", async () => {
    threeProjects();
    expect(await screen.findByText("4 of 10 (40%)")).toBeInTheDocument();
    expect(names()).toEqual(["cherries", "apples", "bananas"]);
    expect(screen.getByRole("progressbar", { name: "cherries run 1" })).toBeInTheDocument();
    expect(screen.getAllByRole("progressbar")).toHaveLength(1);
    expect(screen.queryByText(/10 of 10/)).not.toBeInTheDocument();
    expect(screen.getByText("finished")).toBeInTheDocument();
  });

  it("searches the projects by name and by state", async () => {
    const user = userEvent.setup();
    threeProjects();
    const search = await screen.findByRole("searchbox", { name: "Search projects" });
    await user.type(search, "NAN");
    expect(names()).toEqual(["bananas"]);
    await user.clear(search);
    await user.type(search, "runn");
    expect(names()).toEqual(["cherries"]);
    await user.clear(search);
    await user.type(search, "kiwi");
    expect(screen.getByText("No project matches “kiwi”.")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("sorts by a column, and on the third click goes back to running first", async () => {
    const user = userEvent.setup();
    threeProjects();
    await screen.findByText("4 of 10 (40%)");
    const outputs = screen.getByRole("button", { name: "Outputs" });
    await user.click(outputs);
    expect(names()).toEqual(["bananas", "cherries", "apples"]);
    expect(screen.getByRole("columnheader", { name: "Outputs" })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    await user.click(outputs);
    expect(names()).toEqual(["apples", "cherries", "bananas"]);
    await user.click(outputs);
    expect(names()).toEqual(["cherries", "apples", "bananas"]);
    // A project with no data has no row count: last, whichever way.
    const rows = screen.getByRole("button", { name: "Rows" });
    await user.click(rows);
    expect(names().at(-1)).toBe("bananas");
    await user.click(rows);
    expect(names().at(-1)).toBe("bananas");
  });

  it("creates a project from a file and uploads the file to it", async () => {
    const user = userEvent.setup();
    const appended = fakeFormData();
    const calls = fakeApi({
      "GET /api/projects": [],
      "GET /api/status": { engine_running: true, runs: [] },
      "POST /api/projects": project,
      "POST /api/projects/p1/dataset": project.dataset,
      "GET /api/projects/p1": project,
    });
    const { router } = renderApp("/projects");
    await screen.findByText("No projects yet");
    await user.upload(screen.getByLabelText("Data file"), file());
    expect(screen.getByRole("textbox", { name: "Project name" })).toHaveValue("field notes");
    await user.click(screen.getByRole("button", { name: "Create project" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/projects/p1/data"));
    expect(calls.find((c) => c.path === "/api/projects" && c.method === "POST")?.body).toEqual({
      name: "field notes",
      mode: "text",
    });
    expect(calls.some((c) => c.path === "/api/projects/p1/dataset")).toBe(true);
    expect(appended).toEqual([["file", expect.objectContaining({ name: "field notes.csv" })]]);
  });

  it("takes the project back when its file is refused", async () => {
    const user = userEvent.setup();
    fakeFormData();
    const calls = fakeApi({
      "GET /api/projects": [],
      "GET /api/status": { engine_running: true, runs: [] },
      "POST /api/projects": project,
      "POST /api/projects/p1/dataset": Response.json({ detail: "the file has no rows" }, { status: 422 }),
      "DELETE /api/projects/p1": new Response(null, { status: 204 }),
    });
    renderApp("/projects");
    await screen.findByText("No projects yet");
    await user.upload(screen.getByLabelText("Data file"), file());
    await user.click(screen.getByRole("button", { name: "Create project" }));
    expect(await screen.findByText(/the file has no rows/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "DELETE" && c.path === "/api/projects/p1")).toBe(true);
  });

  const config = () => new File(["OutputColumn,PromptTemplate"], "config.csv", { type: "text/csv" });

  it("adds a config file's columns with the data, and passes its warnings on", async () => {
    const user = userEvent.setup();
    const appended = fakeFormData();
    const calls = fakeApi({
      "GET /api/projects": [],
      "GET /api/status": { engine_running: true, runs: [] },
      "POST /api/projects": project,
      "POST /api/projects/p1/dataset": project.dataset,
      "POST /api/projects/p1/config": { columns: [], warnings: ["a made-up warning"] },
      "GET /api/projects/p1": project,
      "GET /api/projects/p1/columns": [],
    });
    const { router } = renderApp("/projects");
    await screen.findByText("No projects yet");
    expect(screen.getByRole("link", { name: "job schema (JSON)" })).toHaveAttribute(
      "href",
      "/api/planspec/schema",
    );
    await user.upload(screen.getByLabelText("Data file"), file());
    await user.upload(screen.getByLabelText("Config file (optional)"), config());
    await user.click(screen.getByRole("button", { name: "Create project" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/projects/p1/columns"));
    expect(await screen.findByRole("list", { name: "Import warnings" })).toHaveTextContent(
      "a made-up warning",
    );
    const uploads = calls.filter((c) => c.method === "POST").map((c) => c.path);
    expect(uploads).toEqual(["/api/projects", "/api/projects/p1/dataset", "/api/projects/p1/config"]);
    expect(appended.map(([, sent]) => (sent as File).name)).toEqual(["field notes.csv", "config.csv"]);
  });

  it("takes the project back when its config file is refused", async () => {
    const user = userEvent.setup();
    fakeFormData();
    const calls = fakeApi({
      "GET /api/projects": [],
      "GET /api/status": { engine_running: true, runs: [] },
      "POST /api/projects": project,
      "POST /api/projects/p1/dataset": project.dataset,
      "POST /api/projects/p1/config": Response.json(
        { detail: "the config file has no output columns" },
        { status: 422 },
      ),
      "DELETE /api/projects/p1": new Response(null, { status: 204 }),
    });
    renderApp("/projects");
    await screen.findByText("No projects yet");
    await user.upload(screen.getByLabelText("Data file"), file());
    await user.upload(screen.getByLabelText("Config file (optional)"), config());
    await user.click(screen.getByRole("button", { name: "Create project" }));
    expect(await screen.findByText(/has no output columns/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === "DELETE" && c.path === "/api/projects/p1")).toBe(true);
  });

  it("says which runs took random rows, and by which seed", async () => {
    const counts = { total: 4, done: 4, skipped: 0, failed: 0, pending: 0 };
    const run = (number: number, sample_rows: number | null, sample_seed: number | null) => ({
      id: `r${number}`,
      number,
      status: "finished",
      wait_reason: null,
      counts,
      models: ["tiny:1b"],
      sample_rows,
      sample_seed,
      started_at: null,
    });
    fakeApi({
      "GET /api/projects/p1": project,
      "GET /api/projects/p1/runs": [run(1, 2, null), run(2, 2, 0), run(3, null, null)],
    });
    renderApp("/projects/p1/runs");
    expect(await screen.findByText("random sample of 2, seed 0")).toBeInTheDocument();
    expect(screen.getByText("sample of 2")).toBeInTheDocument();
    expect(screen.getByText("all")).toBeInTheDocument();
  });

  it("asks for random rows, by a seed when one is given", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 1 },
      "GET /api/projects/p1/runs": [],
      "GET /api/hosts": [host("a", [machine("a")])],
      "POST /api/projects/p1/runs/preview": {
        machines: [],
        unprobed_hosts: [],
        wait_reason: null,
        needs: [],
        cells: 2,
      },
      "POST /api/projects/p1/runs": { id: "r9" },
    });
    const { router } = renderApp("/projects/p1/runs");
    await user.click(await screen.findByRole("button", { name: "Run a sample…" }));
    expect(await screen.findByRole("radio", { name: "The first rows" })).toBeChecked();
    expect(screen.queryByRole("textbox", { name: "Seed" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: "Rows picked at random" }));
    const seed = screen.getByRole("textbox", { name: "Seed" });
    await user.type(seed, "-4");
    expect(screen.getByRole("button", { name: "Run the sample" })).toBeDisabled();
    expect(screen.getByText(/A seed is a whole number/)).toBeInTheDocument();
    await user.clear(seed);
    await user.type(seed, "41");
    await user.click(screen.getByRole("button", { name: "Run the sample" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/runs/r9"));
    const sent = calls.filter((c) => c.method === "POST" && c.path === "/api/projects/p1/runs");
    expect(sent.map((c) => c.body)).toEqual([
      {
        models: expect.any(Array),
        sample_rows: 10,
        sample_mode: "random",
        sample_seed: 41,
        priority: 0,
      },
    ]);
  });

  it("says there is no machine yet, and starts nothing", async () => {
    const user = userEvent.setup();
    fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 1 },
      "GET /api/projects/p1/runs": [],
      "GET /api/hosts": [],
    });
    renderApp("/projects/p1/runs");
    await user.click(await screen.findByRole("button", { name: "Start a run…" }));
    expect(await screen.findByRole("region", { name: "Machines" })).toHaveTextContent("None yet.");
    expect(screen.getByRole("button", { name: "Start the run" })).toBeDisabled();
  });

  it("says why a machine is left out, and sends the sample size", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/projects/p1": { ...project, column_count: 2 },
      "GET /api/projects/p1/runs": [],
      "GET /api/hosts": [
        host("a", [machine("a")]),
        host("b", [machine("b", { trusted: false })]),
        host("c", []),
      ],
      // The dialog asks the server what a run would do (T36), as it does:
      // the engine's rule is the server's alone.
      "POST /api/projects/p1/runs/preview": (call: Call) => {
        const body = call.body as { models: string[]; sample_rows: number | null };
        const rows = Math.min(body.sample_rows ?? 3, 3);
        return {
          project_id: "p1",
          dataset_id: "d1",
          columns: ["title", "notes"],
          rows,
          cells: rows * 2,
          models: body.models,
          sample_rows: body.sample_rows,
          priority: 0,
          machines: [
            {
              machine_id: "m-a",
              host_name: "a",
              name: "a",
              allowed: true,
              reason: null,
              label: "a/a",
            },
            {
              machine_id: "m-b",
              host_name: "b",
              name: "b",
              allowed: false,
              reason: "not trusted",
              label: "b/b",
            },
          ],
          unprobed_hosts: ["c"],
          wait_reason: null,
          needs: [],
        };
      },
      "POST /api/projects/p1/runs": { id: "r9" },
    });
    const { router } = renderApp("/projects/p1/runs");
    await user.click(await screen.findByRole("button", { name: "Run a sample…" }));
    const machines = await screen.findByRole("region", { name: "Machines" });
    expect(await within(machines).findByText("a/a")).toBeInTheDocument();
    expect(within(machines).getByText("a/a").parentElement).toHaveTextContent("will be used");
    expect(within(machines).getByText("b/b").parentElement).toHaveTextContent("not trusted");
    expect(machines).toHaveTextContent("c: never answered a probe");
    const rows = screen.getByRole("spinbutton", { name: "Sample rows" });
    await user.clear(rows);
    await user.type(rows, "2");
    expect(await screen.findByText("4 cells")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Run the sample" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/runs/r9"));
    expect(calls.find((c) => c.method === "POST" && c.path === "/api/projects/p1/runs")?.body).toEqual(
      {
        models: ["tiny:1b"],
        sample_rows: 2,
        priority: 0,
      },
    );
  });
});

describe("assessMachines", () => {
  const hosts = [
    host("a", [machine("a", { drained: true })]),
    host("b", [machine("b", { healthy: false })]),
    host("c", [machine("c")], { enabled: false }),
    host("d", [machine("d", { models: ["other"] })]),
    host("e", [machine("e", { trusted: false, drained: true })]),
  ] as Host[];

  it("gives the reasons of the engine, in its order", () => {
    expect(assessMachines(hosts, ["tiny:1b"], null).map((m) => m.reason)).toEqual([
      "drained",
      "down",
      "its host is disabled",
      "does not have tiny:1b (has other)",
      "not trusted",
    ]);
    expect(assessMachines(hosts, ["tiny:1b"], ["m-a"])[1].reason).toBe("not allowed by the project");
  });

  it("lists first the model that most usable machines have", () => {
    const two = [host("a", [machine("a", { models: ["z"] })]), host("b", [machine("b", { models: ["a"], trusted: false })])];
    expect(knownModels(two as Host[], null)).toEqual(["z", "a"]);
  });

  it("never offers an image server's models as chat models", () => {
    const mixed = [
      host("a", [machine("a", { models: ["tiny:1b"] })]),
      host("pictures", [machine("pictures", { models: ["org/image-model"] })], { kind: "sd" }),
    ] as Host[];
    expect(knownModels(mixed, null)).toEqual(["tiny:1b"]);
    expect(assessMachines(mixed, ["tiny:1b"], null).map((m) => m.label)).toEqual(["a/a"]);
  });
});
