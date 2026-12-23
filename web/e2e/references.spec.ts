/**
 * Reference files on screen (T43): a file is added and indexed, a column is set
 * to look things up, and the run inspector names the passages an answer was
 * given with. Against `odt serve` and fake Ollama servers. Synthetic data only.
 *
 * ODT_E2E_SHOTS=<folder> saves a screenshot of every step.
 */
import { expect, test, type Page } from "@playwright/test";
import { FAST_MACHINE, TOKEN } from "./settings";

const PROJECT = "Synthetic references";
const ROWS = ["fracture of the arm", "high blood sugar", "fever and cough"];
const NOTES = ["note", ...ROWS].join("\n");
const CODES = [
  "term,code",
  "fracture of the arm,S52",
  "fracture of the leg,S82",
  "high blood sugar,E11",
  "fever and cough,R50",
].join("\n");

test.describe.configure({ mode: "serial" });

let projectId = "";
let problems: string[] = [];

test.beforeEach(({ page, baseURL }) => {
  problems = [];
  page.on("pageerror", (error) => problems.push(`${page.url()}: ${error.message}`));
  page.on("console", (message) => {
    if (message.type() === "error" && !message.text().startsWith("Failed to load resource"))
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

async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Admin token").fill(TOKEN);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).not.toHaveURL(/\/login/);
}

/** A project with its data and one column, and the fast machine: other specs
 * cover the screens that make them. */
async function setUp(page: Page) {
  const headers = { Authorization: `Bearer ${TOKEN}` };
  const post = async (path: string, options: object = {}) => {
    const response = await page.request.post(path, { headers, ...options });
    expect(response.ok(), `POST ${path}: ${await response.text()}`).toBe(true);
    return response.json();
  };
  const hosts = await (await page.request.get("/api/hosts", { headers })).json();
  if (!hosts.some((host: { base_url: string }) => host.base_url === FAST_MACHINE)) {
    const host = await post("/api/hosts", {
      data: { name: "desk", kind: "ollama", base_url: FAST_MACHINE },
    });
    await post(`/api/hosts/${host.id}/probe`);
  }
  const project = await post("/api/projects", { data: { name: PROJECT } });
  await post(`/api/projects/${project.id}/dataset`, {
    multipart: { file: { name: "notes.csv", mimeType: "text/csv", buffer: Buffer.from(NOTES) } },
  });
  await post(`/api/projects/${project.id}/columns`, {
    data: { name: "code", prompt: "Give the code of {note}.", explain: false },
  });
  return project.id as string;
}

test("on a computer: a reference file, a column that looks things up, its sources", async ({
  page,
}) => {
  await signIn(page);
  projectId = await setUp(page);

  await page.goto(`/projects/${projectId}/references`);
  await expect(page.getByText("No reference files yet")).toBeVisible();
  const form = page.getByRole("form", { name: "Add a reference file" });
  await form.getByRole("combobox", { name: "Embedding model" }).fill("tiny:1b");
  await form
    .getByLabel("Reference file")
    .setInputFiles({ name: "codes.csv", mimeType: "text/csv", buffer: Buffer.from(CODES) });
  await form.getByRole("button", { name: "Add file" }).click();
  const files = page.getByRole("table", { name: "Reference files" });
  await expect(files).toContainText("Ready · 4 passages");
  await shot(page, "r01-references");

  await page.getByRole("link", { name: "Output columns →" }).click();
  const panel = page.getByRole("region", { name: "Reference data" });
  await panel.getByRole("checkbox", { name: /Look things up/ }).check();
  await panel.getByLabel("Passages per row").fill("2");
  await panel.getByRole("button", { name: "Save reference data" }).click();
  await expect(panel.getByRole("status")).toHaveText("Reference settings saved");
  await expect(page.getByRole("region", { name: "Preview" })).toContainText(
    "the 2 closest passages",
  );
  await panel.scrollIntoViewIfNeeded();
  await shot(page, "r02-column");

  await page.getByRole("button", { name: "Run a sample…" }).click();
  const dialog = page.getByRole("dialog", { name: "Start a run" });
  await dialog.getByRole("button", { name: "Run the sample" }).click();
  const header = page.getByRole("banner");
  await expect(header).toContainText(`${ROWS.length} / ${ROWS.length} cells`, { timeout: 30_000 });
  await expect(header).toContainText("finished");

  await page.locator('[role="gridcell"][aria-selected]').first().click();
  const sources = page.getByRole("region", { name: "Sources" });
  await expect(sources).toContainText("[1] codes.csv — row 0");
  await expect(sources).toContainText("[2] codes.csv — row 1");
  await shot(page, "r03-sources");
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the reference files are edited on a computer (DESIGN §13)", async ({ page }) => {
    await signIn(page);
    await page.goto(`/projects/${projectId}/references`);
    await expect(page.getByText("Open on a computer to edit")).toBeVisible();
    const sideways = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(sideways).toBeLessThanOrEqual(0);
    await shot(page, "r04-phone-references");
  });
});
