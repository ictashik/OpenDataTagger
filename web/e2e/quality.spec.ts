/**
 * Quality on screen (T36): a cascade column hands every answer on, the votes
 * show in the run inspector with their machine, and an unservable model is
 * visible in the start dialog before the run starts. Against `odt serve` and
 * fake Ollama servers. Synthetic data only.
 *
 * ODT_E2E_SHOTS=<folder> saves a screenshot of every step.
 */
import { expect, test, type Page } from "@playwright/test";
import { FAST_MACHINE, TOKEN } from "./settings";

const PROJECT = "Synthetic quality";
const ROWS = 4;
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

test("on a computer: a cascade column, its votes, and an unservable model before the run", async ({
  page,
}) => {
  await signIn(page);

  // The fleet: one fast fake machine with tiny:1b.
  await rail(page, "Fleet").click();
  await page.getByRole("textbox", { name: "Host name" }).fill("desk");
  await page.getByRole("textbox", { name: "Address" }).fill(FAST_MACHINE);
  await page.getByRole("button", { name: "Add and probe" }).click();
  await expect(page.getByRole("button", { name: "Drain desk/desk" })).toBeVisible();

  // The project and its one bool column.
  await rail(page, "Projects").click();
  await page
    .getByLabel("Data file")
    .setInputFiles({ name: "notes.csv", mimeType: "text/csv", buffer: Buffer.from(CSV) });
  await page.getByLabel("Project name").fill(PROJECT);
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByRole("table", { name: "Data rows" })).toContainText("synthetic note 1");

  await page.getByRole("link", { name: "Output columns →" }).click();
  const editor = page.getByRole("form", { name: "Column settings" });
  await editor.getByRole("textbox", { name: "Name", exact: true }).fill("urgent");
  await editor.getByLabel("Answer type").selectOption({ label: "Yes or no" });
  await editor.getByRole("textbox", { name: "Prompt" }).fill("Is {note} urgent?");
  await editor.getByRole("button", { name: "Add column" }).click();
  await expect(editor.getByRole("status")).toHaveText("Saved");

  // The quality panel joins the editor of the saved column (T36).
  await page
    .getByRole("navigation", { name: "Columns" })
    .getByRole("button", { name: /^urgent/ })
    .click();
  const quality = page.getByRole("region", { name: "Quality" });
  await expect(quality).toContainText("Up to 1 call for one cell");

  // Cascade: every answer is handed on — both first answers are checked, so
  // the fake's answer always escalates. First to a model no machine has.
  await quality.getByRole("radio", { name: /Cascade/ }).check();
  await expect(quality).toContainText("Up to 2 calls for one cell");
  await quality.getByLabel("Escalate to").fill("ghost:1b");
  const handed = quality.getByRole("group", { name: "First answers handed on" });
  await handed.getByRole("checkbox", { name: "yes", exact: true }).check();
  await handed.getByRole("checkbox", { name: "no", exact: true }).check();
  await quality.getByRole("button", { name: "Save quality" }).click();
  await expect(quality.getByRole("status")).toHaveText("Quality saved");

  // T36's accept: the unservable model is visible before the run starts. The
  // start dialog asks the server (POST /runs/preview) instead of repeating
  // the engine's machine rule on the client.
  await page.getByRole("button", { name: "Run a sample…" }).click();
  const dialog = page.getByRole("dialog", { name: "Start a run" });
  await dialog.getByLabel("Sample rows").fill(String(ROWS));
  await expect(dialog).toContainText(`${ROWS} cells`);
  await expect(dialog).toContainText("ghost:1b");
  await expect(dialog).toContainText("no machine has it; the run will wait");
  await expect(dialog).toContainText("desk/desk");
  await expect(dialog).toContainText("will be used");
  await shot(page, "q01-unservable-before-the-run");

  // Now the escalation is a model the machine has: the run answers, and the
  // answer it gives is escalated by the same machine.
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await quality.getByLabel("Escalate to").fill("tiny:1b");
  await quality.getByRole("button", { name: "Save quality" }).click();
  await expect(quality.getByRole("status")).toHaveText("Quality saved");

  await page.getByRole("button", { name: "Run a sample…" }).click();
  await dialog.getByRole("button", { name: "Run the sample" }).click();
  await finished(page, ROWS);
  await shot(page, "q02-sample-run");

  // Every vote of a cell, with its machine, in the run inspector.
  await page.locator('[role="gridcell"][aria-selected]').first().click();
  const votes = page.getByRole("region", { name: "Votes" });
  await expect(votes).toContainText("the run's model's first answer");
  await expect(votes).toContainText("the escalation's answer");
  await expect(votes).toContainText("tiny:1b");
  // A vote names the machine that gave it (§19), not its host.
  await expect(votes).toContainText("desk · tiny:1b");
  await shot(page, "q03-votes");
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the quality run, as a phone sees it: status only (DESIGN §13)", async ({ page }) => {
    await signIn(page);
    await page.goto("/runs");
    const newest = page.getByRole("link", { name: new RegExp(`${PROJECT} · run 1`) });
    await expect(newest).toBeVisible();
    await shot(page, "q04-phone-runs");
    await newest.click();
    await expect(page.getByRole("heading", { name: "Run status" })).toBeVisible();
    await expect(page.getByText(`${PROJECT} · run 1`)).toBeVisible();
    const sideways = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(sideways).toBeLessThanOrEqual(0);
    await shot(page, "q05-phone-status");
  });
});