/**
 * The Models page in a real browser (T47): pull and delete on an Ollama server,
 * downloads through an image server with a token, and its activity and load.
 * It starts its own fake servers on free ports, and removes its hosts
 * afterwards: the other journeys start from an empty server. Synthetic data only.
 *
 * ODT_E2E_SHOTS=<folder> saves a screenshot of every step.
 */
import { spawn, type ChildProcess } from "node:child_process";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { TOKEN } from "./settings";

const AUTHORIZED = { Authorization: `Bearer ${TOKEN}` };
/** Stands in for the memory and disk of the computer running the test. */
const COMPUTER = {
  source: "this computer",
  backend: "cuda",
  device: "Synthetic GPU",
  vram_total_mb: 24576,
  vram_free_mb: 20480,
  ram_mb: 65536,
  disk_total_bytes: 1_000_000_000_000,
  disk_free_bytes: 640_000_000_000,
  torch: null,
  diffusers: null,
  warning: null,
};
const HUB_TOKEN = `hf_${"e2e".repeat(8)}`;
const IMAGE_MODEL = "fake/pictures";

test.describe.configure({ mode: "serial" });

const fakes: ChildProcess[] = [];
const hosts: Record<"desk" | "pictures", string> = { desk: "", pictures: "" };
let imageServer = "";

/** A fake server of the Python package; resolves with the address it prints. */
function fake(module: string, ...args: string[]): Promise<string> {
  const child = spawn(
    "uv",
    ["run", "--locked", "--project", "..", "python", "-m", module, "--port", "0", ...args],
    // Its own group, so that stopping it stops what uv started.
    { stdio: ["ignore", "pipe", "inherit"], detached: true },
  );
  fakes.push(child);
  return new Promise((resolve, reject) => {
    child.stdout!.once("data", (data) => resolve(String(data).split("\n")[0].trim()));
    child.once("exit", (code) => reject(new Error(`${module} stopped with ${code}`)));
  });
}

async function addHost(
  request: APIRequestContext,
  name: string,
  kind: "ollama" | "sd",
  url: string,
): Promise<string> {
  const added = await request.post("/api/hosts", {
    headers: AUTHORIZED,
    data: { name, kind, base_url: url },
  });
  expect(added.ok(), await added.text()).toBeTruthy();
  const { id } = (await added.json()) as { id: string };
  await request.post(`/api/hosts/${id}/probe`, { headers: AUTHORIZED });
  return id;
}

test.beforeAll(async ({ request }) => {
  const [ollama, sd] = await Promise.all([
    fake(
      "odt.testing.fake_server",
      ...["--model", "llama3.2:1b", "--model", "nomic-embed-text:latest"],
      ...["--pull-seconds", "4"],
    ),
    fake(
      "odt.testing.fake_sd",
      ...["--download-seconds", "4", "--delay", "20", "--offer-lora", "synthetic/line-art-lora"],
    ),
  ]);
  imageServer = sd;
  hosts.desk = await addHost(request, "e2e-desk", "ollama", ollama);
  hosts.pictures = await addHost(request, "e2e-pictures", "sd", sd);
});

test.afterAll(async ({ request }) => {
  for (const id of Object.values(hosts)) {
    if (id) await request.delete(`/api/hosts/${id}`, { headers: AUTHORIZED });
  }
  for (const child of fakes) {
    if (child.pid && child.exitCode === null) process.kill(-child.pid, "SIGTERM");
  }
});

/** Console errors, crashes and requests that leave the server: none are wanted. */
let problems: string[] = [];

test.beforeEach(({ page, baseURL }) => {
  problems = [];
  page.on("pageerror", (error) => problems.push(`${page.url()}: ${error.message}`));
  page.on("console", (message) => {
    if (message.type() === "error" && !/Failed to load resource/.test(message.text()))
      problems.push(`${page.url()}: ${message.text()}`);
  });
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.protocol !== "blob:" && url.protocol !== "data:" && url.origin !== baseURL)
      problems.push(`another origin: ${request.url()}`);
  });
  page.on("response", (response) => {
    if (response.status() >= 500) problems.push(`${response.status()} ${response.url()}`);
  });
});

test.afterEach(() => expect(problems).toEqual([]));

async function shot(page: Page, name: string) {
  const folder = process.env.ODT_E2E_SHOTS;
  if (folder) await page.screenshot({ path: `${folder}/${name}.png` });
}

/** Screenshots show made-up hardware, not that of whoever runs the test. */
async function syntheticComputer(page: Page) {
  await page.route(`**/api/hosts/${hosts.desk}/models`, async (route) => {
    const response = await route.fetch();
    const listing = (await response.json()) as {
      system: unknown;
      models: { min_memory_mb: number | null; fit: string | null }[];
    };
    expect(listing.system).toMatchObject({ source: "this computer" });
    const models = listing.models.map((model) => {
      if (model.fit === null || model.min_memory_mb === null) return model;
      return { ...model, fit: model.min_memory_mb <= COMPUTER.vram_total_mb ? "gpu" : "slow" };
    });
    await route.fulfill({ response, json: { ...listing, system: COMPUTER, models } });
  });
}

async function signIn(page: Page) {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
  await page.getByLabel("Admin token").fill(TOKEN);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).not.toHaveURL(/\/login/);
}

const region = (page: Page, name: string) => page.getByRole("region", { name, exact: true });
const table = (page: Page, name: string) => page.getByRole("table", { name, exact: true });

test("on a computer: pull and delete on an Ollama server", async ({ page }) => {
  await syntheticComputer(page);
  await signIn(page);
  await page.getByRole("link", { name: "Models", exact: true }).click();
  await page.goto(`/models?host=${hosts.desk}`);
  await expect(table(page, "On e2e-desk")).toContainText("llama3.2:1b");
  await expect(region(page, "Machine")).toContainText("This computer");
  await shot(page, "m01-ollama");

  await page.getByRole("button", { name: "Pull gemma2:2b" }).click();
  const bar = page.getByRole("progressbar", { name: "Downloading gemma2:2b" });
  await expect(bar).toBeVisible();
  await expect(bar).toHaveAttribute("aria-valuenow", /^[1-9]\d$/);
  await expect(table(page, "Can be added")).toContainText(/● downloading \d+ %/);
  await region(page, "Downloads").scrollIntoViewIfNeeded();
  await shot(page, "m02-pulling");
  await expect(table(page, "On e2e-desk")).toContainText("gemma2:2b", { timeout: 30_000 });
  await expect(region(page, "Downloads")).toContainText("✓ done");

  // A cloud tag is refused, and said why.
  await page.getByRole("combobox", { name: "Model name" }).fill("gpt-oss:120b-cloud");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("alert")).toContainText("Ollama's cloud");
  await shot(page, "m03-cloud-refused");

  // Delete, by keyboard.
  await page.getByRole("button", { name: "Delete gemma2:2b" }).focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Delete gemma2:2b from e2e-desk?" });
  await expect(dialog).toBeVisible();
  await shot(page, "m04-confirm-delete");
  await dialog.getByRole("button", { name: "Delete model" }).press("Enter");
  await expect(dialog).toBeHidden();
  await expect(table(page, "On e2e-desk")).not.toContainText("gemma2:2b");
});

test("on a computer: download through an image server and watch it", async ({ page, request }) => {
  await signIn(page);
  await page.goto("/models");
  await page.getByRole("navigation", { name: "Hosts" }).getByRole("link", { name: /e2e-pictures/ }).click();
  const load = region(page, "Activity and load");
  await expect(load).toContainText("○ idle");
  await expect(region(page, "Machine")).toContainText("Fake GPU");
  await shot(page, "m05-image-server");

  await page.getByRole("combobox", { name: "Repository id" }).fill("synthetic/gated-model");
  await page.getByLabel("Access token").fill(HUB_TOKEN);
  await page.getByRole("button", { name: "Download", exact: true }).click();
  await expect(page.getByLabel("Access token")).toHaveValue("");
  await expect(
    page.getByRole("progressbar", { name: "Downloading synthetic/gated-model" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Download synthetic/line-art-lora" }).click();
  await expect(
    page.getByRole("progressbar", { name: "Downloading synthetic/line-art-lora" }),
  ).toBeVisible();
  await shot(page, "m06-downloading");
  const here = table(page, "On e2e-pictures");
  await expect(here).toContainText("synthetic/gated-model", { timeout: 30_000 });
  await expect(here).toContainText("synthetic/line-art-lora", { timeout: 30_000 });
  expect(await page.content()).not.toContain(HUB_TOKEN);

  // A generation, so that there is something to watch.
  const generating = request
    .post(`${imageServer}/generate`, { data: { model_id: IMAGE_MODEL, prompt: "a synthetic shape" } })
    .catch(() => null);
  await expect(load).toContainText("● generating");
  await expect(load).toContainText("GPU memory");
  await load.scrollIntoViewIfNeeded();
  await shot(page, "m07-generating");
  await page.emulateMedia({ colorScheme: "dark" });
  await shot(page, "m07-generating-dark");
  await page.emulateMedia({ colorScheme: "light" });
  await request.post(`${imageServer}/cancel`);
  await generating;
  await expect(load).toContainText("○ idle");
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("Models says to use a computer (DESIGN §13)", async ({ page }) => {
    await signIn(page);
    await page.goto("/models");
    await expect(page.getByText("Open on a computer to edit")).toBeVisible();
    await shot(page, "m08-phone");
  });
});
