import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fakeApi, host, machine } from "@/features/projects/fakeApi";
import { renderApp } from "@/test/renderApp";
import { formatBytes, formatMemory } from "./format";

const model = (name: string, fields: Record<string, unknown> = {}) => ({
  name,
  label: name,
  kind: "chat",
  installed: true,
  size_bytes: 4_900_000_000,
  family: null,
  parameter_size: null,
  quantization: null,
  min_memory_mb: null,
  fit: null,
  gated: false,
  notes: null,
  blocked: null,
  ...fields,
});

const listing = (fields: Record<string, unknown> = {}) => ({
  host_id: "h-desk",
  kind: "ollama",
  error: null,
  can_pull: true,
  can_delete: true,
  models: [],
  system: null,
  jobs: [],
  ...fields,
});

const job = (fields: Record<string, unknown> = {}) => ({
  id: "j1",
  name: "mistral:7b",
  kind: "model",
  state: "queued",
  message: "Queued.",
  percent: null,
  bytes_done: null,
  bytes_total: null,
  bytes_per_second: null,
  eta_seconds: null,
  ...fields,
});

const desk = host("desk", [machine("desk")]);
const pictures = host("pictures", [], { kind: "sd" });

const activity = {
  error: null,
  loaded_model: "some/model",
  state: "generating",
  detail: "Step 4/30",
  log: ["Loading weights", "Model ready"],
  cpu_percent: 41.6,
  ram_used_mb: 8192,
  ram_total_mb: 32768,
  gpu: {
    backend: "cuda",
    device: "GPU",
    utilization_percent: 97,
    vram_used_mb: 2048,
    vram_total_mb: 8192,
    temperature_c: 61,
  },
};

const imageListing = (fields: Record<string, unknown> = {}) =>
  listing({
    host_id: "h-pictures",
    kind: "sd",
    can_delete: false,
    system: {
      source: "image server",
      backend: "cuda",
      device: "GPU",
      vram_total_mb: 8192,
      vram_free_mb: 6144,
      ram_mb: 32768,
      disk_total_bytes: null,
      disk_free_bytes: null,
      torch: "2.5",
      diffusers: "0.31",
      warning: null,
    },
    ...fields,
  });

const sent = (calls: { method: string; body: unknown }[], method: string) =>
  calls.filter((call) => call.method === method);

describe("models", () => {
  it("shows what a host has, what can be added and the machine", async () => {
    fakeApi({
      "GET /api/hosts": [desk],
      "GET /api/hosts/h-desk/models": listing({
        models: [
          model("llama3.2:1b", { family: "llama", parameter_size: "1B", quantization: "Q4_0" }),
          model("vast:cloud", { blocked: "Runs in Ollama's cloud: ODT sends it nothing." }),
          model("mistral:7b", { installed: false, fit: "gpu", min_memory_mb: 6144 }),
          model("huge:70b", { installed: false, fit: "no", min_memory_mb: 49152 }),
        ],
        system: {
          source: "this computer",
          backend: "cuda",
          device: "Test GPU",
          vram_total_mb: 8192,
          vram_free_mb: null,
          ram_mb: 16384,
          disk_total_bytes: 500e9,
          disk_free_bytes: 200e9,
          torch: null,
          diffusers: null,
          warning: null,
        },
      }),
    });
    renderApp("/models");
    const here = await screen.findByRole("table", { name: "On desk" });
    expect(here).toHaveTextContent("llama · 1B · Q4_0");
    expect(here).toHaveTextContent("4.9 GB");
    expect(here).toHaveTextContent("ODT sends it nothing");
    const offered = screen.getByRole("table", { name: "Can be added" });
    expect(offered).toHaveTextContent("✓ fits the GPU");
    expect(offered).toHaveTextContent("! too big");
    const computer = screen.getByRole("region", { name: "Machine" });
    expect(computer).toHaveTextContent("200.0 GB free of 500.0 GB");
    expect(computer).toHaveTextContent("GPU 8 GB · RAM 16 GB");
  });

  it("pulls a model, follows it, and asks again what the host has", async () => {
    const user = userEvent.setup();
    let asked = 0;
    let pulled = false;
    const calls = fakeApi({
      "GET /api/hosts": [desk],
      "GET /api/hosts/h-desk/models": () =>
        listing({
          models: [model("mistral:7b", { installed: pulled })],
          jobs: asked > 0 && !pulled ? [job()] : [],
        }),
      "POST /api/hosts/h-desk/models/pull": () => {
        asked = 1;
        return job();
      },
      "GET /api/hosts/h-desk/models/pull/j1": () => {
        asked += 1;
        if (asked === 2) {
          return job({
            state: "downloading",
            message: "pulling abc",
            percent: 40,
            bytes_done: 2e9,
            bytes_total: 5e9,
            bytes_per_second: 10e6,
            eta_seconds: 300,
          });
        }
        pulled = true;
        return job({ state: "complete", message: "Pulled.", percent: 100 });
      },
    });
    renderApp("/models");
    await user.click(await screen.findByRole("button", { name: "Pull mistral:7b" }));
    const bar = await screen.findByRole("progressbar", { name: "Downloading mistral:7b" }, {
      timeout: 4000,
    });
    expect(bar).toHaveAttribute("aria-valuenow", "40");
    // Said in the row that asked for it, too: the list above may be off screen.
    expect(screen.getByRole("table", { name: "Can be added" })).toHaveTextContent(
      "● downloading 40 %",
    );
    expect(screen.getByRole("region", { name: "Downloads" })).toHaveTextContent(
      "2.0 GB of 5.0 GB · 10.0 MB/s · 5 min left · pulling abc",
    );
    await waitFor(
      () =>
        expect(screen.getByRole("table", { name: "On desk" })).toHaveTextContent("mistral:7b"),
      { timeout: 4000 },
    );
    expect(sent(calls, "POST")[0].body).toEqual({ name: "mistral:7b", kind: "model" });
  });

  it("deletes only after saying what that does", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/hosts": [desk],
      "GET /api/hosts/h-desk/models": listing({ models: [model("llama3.2:1b")] }),
      "DELETE /api/hosts/h-desk/models": new Response(null, { status: 204 }),
    });
    renderApp("/models");
    await user.click(await screen.findByRole("button", { name: "Delete llama3.2:1b" }));
    const dialog = screen.getByRole("dialog", { name: "Delete llama3.2:1b from desk?" });
    expect(sent(calls, "DELETE")).toHaveLength(0);
    await user.click(within(dialog).getByRole("button", { name: "Delete model" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.find((c) => c.method === "DELETE")?.search).toBe("?name=llama3.2%3A1b");
  });

  it("sends a token once and keeps none of it", async () => {
    const user = userEvent.setup();
    const token = "hf_" + "k".repeat(24);
    const calls = fakeApi({
      "GET /api/hosts": [pictures],
      "GET /api/hosts/h-pictures/models": imageListing(),
      "GET /api/hosts/h-pictures/activity": activity,
      "POST /api/hosts/h-pictures/models/pull": job({ name: "a/b", kind: "lora" }),
    });
    const { queryClient } = renderApp("/models");
    await user.type(await screen.findByRole("combobox", { name: "Repository id" }), "a/b");
    await user.selectOptions(screen.getByRole("combobox", { name: "What it is" }), "lora");
    const field = screen.getByLabelText("Access token");
    expect(field).toHaveAttribute("type", "password");
    await user.type(field, token);
    await user.click(screen.getByRole("button", { name: "Download" }));
    await waitFor(() => expect(sent(calls, "POST")).toHaveLength(1));
    expect(sent(calls, "POST")[0].body).toEqual({ name: "a/b", kind: "lora", token });
    expect(field).toHaveValue("");
    expect(document.body.innerHTML).not.toContain(token);
    // What TanStack keeps of the request holds no token.
    const kept = queryClient.getMutationCache().getAll();
    expect(kept).toHaveLength(1);
    const variables = kept[0].state.variables as { secret: () => string };
    expect(variables.secret()).toBe("");
    expect(JSON.stringify(variables)).not.toContain(token);
    expect(JSON.stringify(window.localStorage)).not.toContain(token);
  });

  it("asks for the token of a gated model in the form", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      "GET /api/hosts": [pictures],
      "GET /api/hosts/h-pictures/models": imageListing({
        models: [
          model("big/gated", { installed: false, kind: "image", gated: true }),
          model("small/open", { installed: false, kind: "lora" }),
        ],
      }),
      "GET /api/hosts/h-pictures/activity": activity,
      "POST /api/hosts/h-pictures/models/pull": job({ name: "small/open", kind: "lora" }),
    });
    renderApp("/models");
    await user.click(
      await screen.findByRole("button", { name: "Download big/gated with a token" }),
    );
    expect(screen.getByRole("combobox", { name: "Repository id" })).toHaveValue("big/gated");
    expect(screen.getByLabelText("Access token")).toHaveFocus();
    expect(sent(calls, "POST")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Download small/open" }));
    await waitFor(() =>
      expect(sent(calls, "POST")[0]?.body).toEqual({ name: "small/open", kind: "lora" }),
    );
  });

  it("shows the image server's activity and load, host by host", async () => {
    const user = userEvent.setup();
    fakeApi({
      "GET /api/hosts": [desk, pictures],
      "GET /api/hosts/h-desk/models": listing(),
      "GET /api/hosts/h-pictures/models": imageListing(),
      "GET /api/hosts/h-pictures/activity": activity,
    });
    const { router } = renderApp("/models");
    expect(await screen.findByText("No model is here yet.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Activity and load" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: /pictures/ }));
    expect(router.state.location.search).toBe("?host=h-pictures");
    const panel = await screen.findByRole("region", { name: "Activity and load" });
    expect(await within(panel).findByText("● generating")).toHaveClass("text-working");
    expect(panel).toHaveTextContent("Step 4/30");
    expect(panel).toHaveTextContent("In memory: some/model");
    expect(panel).toHaveTextContent("CPU42 %");
    expect(panel).toHaveTextContent("GPU memory2 GB of 8 GB");
    expect(panel).toHaveTextContent("61 °C");
    expect(panel).toHaveTextContent("Recent log (2)");
    expect(screen.getByRole("region", { name: "Machine" })).toHaveTextContent("diffusers 0.31");
  });

  it("says when a host cannot be asked, and offers a router nothing to pull", async () => {
    const user = userEvent.setup();
    fakeApi({
      "GET /api/hosts": [desk, host("fleet", [], { kind: "router" })],
      "GET /api/hosts/h-desk/models": listing({ error: "unreachable: connection refused" }),
      "GET /api/hosts/h-fleet/models": listing({
        kind: "router",
        can_pull: false,
        can_delete: false,
        models: [model("shared:7b")],
      }),
    });
    renderApp("/models");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "desk could not be askedunreachable: connection refused",
    );
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: /fleet/ }));
    expect(await screen.findByRole("table", { name: "On fleet" })).toHaveTextContent("shared:7b");
    expect(screen.queryByRole("button", { name: /Pull|Delete/ })).not.toBeInTheDocument();
    expect(screen.getByText(/managed on the machines behind it/)).toBeInTheDocument();
  });

  it("sends a person with no hosts to Fleet", async () => {
    fakeApi({ "GET /api/hosts": [] });
    renderApp("/models");
    expect(await screen.findByRole("link", { name: "Add one on Fleet" })).toHaveAttribute(
      "href",
      "/fleet",
    );
  });

  it("writes sizes as their publishers do", () => {
    expect([formatBytes(46_000_000), formatBytes(999_999_999), formatBytes(null)]).toEqual([
      "46.0 MB",
      "1.0 GB",
      "—",
    ]);
    expect([formatMemory(512), formatMemory(8192), formatMemory(6000)]).toEqual([
      "512 MB",
      "8 GB",
      "5.9 GB",
    ]);
  });
});
