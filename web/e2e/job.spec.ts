/**
 * The whole job, as a person does it (T28): on a computer, sign in, add a
 * machine, upload, define columns, sample, run everything, review and export;
 * then watch, pause and resume a run on a phone. Against `odt serve` and fake
 * Ollama servers. Synthetic data only.
 *
 * ODT_E2E_SHOTS=<folder> saves a screenshot of every step.
 */
import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";
import { FAST_MACHINE, SLOW_MACHINE, TOKEN } from "./settings";

const PROJECT = "Synthetic notes";
const ROWS = 12;
const CSV = [
  "note,kind",
  ...Array.from({ length: ROWS }, (_, i) => `synthetic note ${i + 1},${i % 2 ? "alpha" : "beta"}`),
].join("\n");

test.describe.configure({ mode: "serial" });

/** Console errors, crashes and requests that leave the server: none are wanted. */
let problems: string[] = [];

test.beforeEach(({ page, baseURL }) => {
  problems = [];
  page.on("pageerror", (error) => problems.push(`${page.url()}: ${error.message}`));
  page.on("console", (message) => {
    // A refusal the screen shows to the person is logged by the browser too.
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
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
  await page.getByLabel("Admin token").fill(TOKEN);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).not.toHaveURL(/\/login/);
}

const rail = (page: Page, name: string) =>
  page.getByRole("navigation", { name: "Main" }).getByRole("link", { name, exact: false });

/** Waits for the run screen to say the run is over, and how many cells it answered. */
async function finished(page: Page, cells: number) {
  const header = page.getByRole("banner");
  await expect(header).toContainText(`${cells} / ${cells} cells`, { timeout: 30_000 });
  await expect(header).toContainText("finished");
}

test("on a computer: from an empty server to an exported file", async ({ page }) => {
  await signIn(page);
  await expect(page.getByText("No projects yet")).toBeVisible();
  await shot(page, "01-projects-empty");

  await rail(page, "Fleet").click();
  await page.getByRole("textbox", { name: "Host name" }).fill("desk");
  await page.getByRole("textbox", { name: "Address" }).fill(FAST_MACHINE);
  await page.getByRole("button", { name: "Add and probe" }).click();
  await expect(page.getByRole("button", { name: "Drain desk/desk" })).toBeVisible();
  await shot(page, "02-fleet");

  await rail(page, "Projects").click();
  await page
    .getByLabel("Data file")
    .setInputFiles({ name: "notes.csv", mimeType: "text/csv", buffer: Buffer.from(CSV) });
  await page.getByLabel("Project name").fill(PROJECT);
  await shot(page, "03-new-project");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByRole("table", { name: "Data rows" })).toContainText("synthetic note 1");
  await shot(page, "04-data");

  await page.getByRole("link", { name: "Output columns →" }).click();
  const editor = page.getByRole("form", { name: "Column settings" });
  await editor.getByRole("textbox", { name: "Name", exact: true }).fill("topic");
  await editor.getByRole("textbox", { name: "Prompt" }).fill("Name the topic of {note}.");
  await shot(page, "05-column-new");
  await editor.getByRole("button", { name: "Add column" }).click();
  await expect(editor.getByRole("status")).toHaveText("Saved");
  await page.getByRole("button", { name: "+ Add a column" }).click();
  // The new, empty form replaces the saved one a moment later; type only into the new one.
  await expect(editor.getByRole("button", { name: "Add column" })).toBeVisible();
  await editor.getByRole("textbox", { name: "Name", exact: true }).fill("urgent");
  await editor.getByLabel("Answer type").selectOption({ label: "Yes or no" });
  await editor.getByRole("textbox", { name: "Prompt" }).fill("Is {note} urgent?");
  await editor.getByRole("button", { name: "Add column" }).click();
  await expect(editor.getByRole("status")).toHaveText("Saved");
  await expect(page.getByRole("region", { name: "Preview" })).toContainText("synthetic note 1");
  await shot(page, "06-columns");

  await editor.getByRole("button", { name: "Run a sample…" }).click();
  const dialog = page.getByRole("dialog", { name: "Start a run" });
  await dialog.getByLabel("Sample rows").fill("3");
  await shot(page, "07-sample-dialog");
  await dialog.getByRole("button", { name: "Run the sample" }).click();
  await finished(page, 6);
  await shot(page, "08-sample-run");

  await rail(page, "Runs").click();
  await page.getByRole("button", { name: "Start a run…" }).click();
  await dialog.getByRole("button", { name: "Start the run" }).click();
  await finished(page, ROWS * 2);
  await shot(page, "09-full-run");

  // The panel separators take the pointer, also beside the grid's sticky cells.
  for (const [name, by] of [["Navigation rail", 60], ["Run inspector", -60]] as const) {
    const separator = page.getByRole("separator", { name });
    const width = Number(await separator.getAttribute("aria-valuenow"));
    const box = (await separator.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + 60);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + by, box.y + 60, { steps: 4 });
    await page.mouse.up();
    await expect(separator).toHaveAttribute("aria-valuenow", String(width + 60));
    await separator.dblclick({ position: { x: 3, y: 60 } });
    await expect(separator).toHaveAttribute("aria-valuenow", String(width));
  }

  // The machines' pane takes the pointer by its top edge.
  const lanes = page.getByRole("separator", { name: "Machines" });
  const height = Number(await lanes.getAttribute("aria-valuenow"));
  const edge = (await lanes.boundingBox())!;
  await page.mouse.move(edge.x + 300, edge.y + edge.height / 2);
  await page.mouse.down();
  await page.mouse.move(edge.x + 300, edge.y + edge.height / 2 - 60, { steps: 4 });
  await page.mouse.up();
  await expect(lanes).toHaveAttribute("aria-valuenow", String(height + 60));
  await lanes.dblclick({ position: { x: 300, y: 3 } });
  await expect(lanes).toHaveAttribute("aria-valuenow", String(height));

  // The inspector folds away, and a click on an answer brings it back.
  const panel = page.getByRole("group", { name: "Selected cell" });
  await page.getByRole("button", { name: "Hide inspector" }).click();
  await expect(panel).toBeHidden();
  const hints = page.getByRole("contentinfo", { name: "Keyboard shortcuts" });
  await expect(hints).not.toContainText("accept");
  await shot(page, "09b-inspector-hidden");

  // How an answer was made, from the grid: only answers can be selected.
  await page.locator('[role="gridcell"][aria-selected]').first().click();
  await expect(panel).toContainText("Row 1 · topic");
  await expect(panel).toContainText("tiny:1b");
  await panel.getByText("Exact prompt").click();
  await expect(panel).toContainText("synthetic note 1");
  await shot(page, "10-inspector");

  // Review: accept the first answer, correct the second.
  await rail(page, "Review").click();
  const current = page.getByRole("region", { name: "Current answer" });
  await expect(current).toContainText("Row 1 · topic");
  await expect(current.getByRole("button", { name: /Accept/ })).toBeVisible();
  await shot(page, "11-review");
  await page.keyboard.press("a");
  await expect(current).toContainText("Row 1 · urgent");
  await page.keyboard.press("e");
  await current.getByRole("radio", { name: "no" }).check();
  await current.getByRole("button", { name: "Save" }).click();
  await expect(current).toContainText("Row 2 · topic");
  await expect(current).toContainText("2 reviewed");
  await page.keyboard.press("e");
  await current.getByRole("textbox", { name: "New value" }).fill("edited by a person");
  await shot(page, "12-review-edit");
  await current.getByRole("button", { name: "Save" }).click();
  await expect(current).toContainText("3 reviewed");

  await rail(page, "Runs").click();
  await expect(page.getByRole("table", { name: "Runs" })).toContainText("sample of 3");
  await shot(page, "13-runs");
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download run 2 as CSV" }).click();
  const file = await download;
  const lines = (await readFile(await file.path(), "utf8")).trim().split(/\r?\n/);
  // Each column brought its explanation (asked for by default), empty from the fake.
  expect(lines[0].replace(/^\uFEFF/, "")).toBe("note,kind,topic,topic_exp,urgent,urgent_exp");
  expect(lines).toHaveLength(ROWS + 1);
  expect(lines[1]).toBe("synthetic note 1,beta,,,no,");
  expect(lines[2]).toContain("edited by a person");

  await rail(page, "Projects").click();
  // A finished run says so, without its progress.
  await expect(page.getByRole("table", { name: "Projects" })).toContainText("finished");
  await expect(page.getByRole("progressbar")).toHaveCount(0);
  await shot(page, "14-projects");
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("watch a run, pause it and resume it", async ({ page }) => {
    await signIn(page);
    // A run that lasts, started as the computer would: on a slow second machine.
    const api = async (method: "get" | "post", path: string, data?: unknown) => {
      const response = await page.request[method](path, { data });
      expect(response.ok(), `${path}: ${await response.text()}`).toBe(true);
      return response.json();
    };
    const host = await api("post", "/api/hosts", {
      name: "attic",
      kind: "ollama",
      base_url: SLOW_MACHINE,
    });
    await api("post", `/api/hosts/${host.id}/probe`);
    const [project] = await api("get", "/api/projects");
    await api("post", `/api/projects/${project.id}/runs`, { models: ["slow:7b"] });

    await page.goto("/runs");
    const newest = page.getByRole("link", { name: new RegExp(`${PROJECT} · run 3`) });
    await expect(newest).toBeVisible();
    await shot(page, "20-phone-runs");
    await newest.click();
    const main = page.getByRole("main");
    await expect(main).toContainText("running");
    await expect(main).toContainText(/[1-9]\d* of 24 cells/);
    await expect(main).toContainText(/Machines working\s*1/);
    await shot(page, "21-phone-running");

    await main.getByRole("button", { name: "Pause" }).click();
    await expect(main).toContainText("paused");
    await expect(main.getByRole("button", { name: "Resume" })).toBeVisible();
    await shot(page, "22-phone-paused");
    // What was already asked finishes; nothing new is asked while paused.
    await expect(main).toContainText(/Machines working\s*0/);
    const done = await main.getByText(/of 24 cells/).textContent();
    await page.waitForTimeout(2_000);
    await expect(main.getByText(/of 24 cells/)).toHaveText(done ?? "");

    await main.getByRole("button", { name: "Resume" }).click();
    await expect(main).toContainText("running");
    await expect(main).toContainText("24 of 24 cells", { timeout: 40_000 });
    await expect(main).toContainText("finished");
    await shot(page, "23-phone-finished");

    const sideways = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(sideways).toBeLessThanOrEqual(0);
  });
});
