/**
 * Image columns as a person uses them (T42): set one up, try a row, run it, see
 * the pictures in the grid and the gallery, and do every gallery action from the
 * keyboard. Against `odt serve` and the fake image server: the pictures are
 * made-up shapes. Deletes its project and host afterwards: the other journeys
 * start from an empty server.
 *
 * ODT_E2E_SHOTS=<folder> saves a screenshot of every step.
 */
import { stat } from "node:fs/promises";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { IMAGE_MACHINE, TOKEN } from "./settings";

const PROJECT = "Synthetic pictures";
const HOST = "studio";
// The fifth row has no subject: its prompt is empty, so it has no picture.
const CSV = [
  "subject,tone",
  "a red kite over a field,bright",
  "a blue boat on still water,calm",
  "a green bicycle by a wall,quiet",
  "a yellow lamp on a desk,warm",
  ",empty",
  "a purple teapot on a table,soft",
].join("\n");
const AUTHORIZED = { Authorization: `Bearer ${TOKEN}` };

test.describe.configure({ mode: "serial" });

let projectId = "";

/** Console errors, crashes and requests that leave the server: none are wanted. */
let problems: string[] = [];

test.beforeAll(async ({ request }) => {
  const created = async (url: string, options: Parameters<APIRequestContext["post"]>[1]) => {
    const response = await request.post(url, { ...options, headers: AUTHORIZED });
    expect(response.ok(), `${url}: ${await response.text()}`).toBeTruthy();
    return (await response.json()) as { id: string };
  };
  projectId = (await created("/api/projects", { data: { name: PROJECT } })).id;
  await created(`/api/projects/${projectId}/dataset`, {
    multipart: { file: { name: "things.csv", mimeType: "text/csv", buffer: Buffer.from(CSV) } },
  });
  await created(`/api/projects/${projectId}/columns`, {
    data: { name: "picture", prompt: "{subject}" },
  });
});

test.afterAll(async ({ request }) => {
  if (projectId) await request.delete(`/api/projects/${projectId}`, { headers: AUTHORIZED });
  const hosts = (await (await request.get("/api/hosts", { headers: AUTHORIZED })).json()) as {
    id: string;
    name: string;
  }[];
  for (const host of hosts.filter((h) => h.name === HOST))
    await request.delete(`/api/hosts/${host.id}`, { headers: AUTHORIZED });
});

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

/** The pictures on screen are drawn before the screen is kept. */
async function shot(page: Page, name: string) {
  const folder = process.env.ODT_E2E_SHOTS;
  if (!folder) return;
  await page.waitForFunction(() =>
    [...document.images].every((image) => image.complete && image.naturalWidth > 0),
  );
  await page.screenshot({ path: `${folder}/${name}.png` });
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

test("on a computer: from a text column to a zip of pictures", async ({ page }) => {
  await signIn(page);

  await rail(page, "Fleet").click();
  await page.getByRole("textbox", { name: "Host name" }).fill(HOST);
  await page.getByLabel("Kind").selectOption({ label: "image server" });
  await page.getByRole("textbox", { name: "Address" }).fill(IMAGE_MACHINE);
  await page.getByRole("button", { name: "Add and probe" }).click();
  await expect(page.getByText(`${HOST} answered`)).toBeVisible();

  // The column's image settings, saved from the keyboard.
  await page.goto(`/projects/${projectId}/columns`);
  const panel = page.getByRole("region", { name: "Images" });
  await panel.getByRole("checkbox", { name: /makes images/ }).press("Space");
  await panel.getByRole("combobox", { name: "Image model" }).selectOption("fake/pictures");
  await panel.getByRole("button", { name: "Landscape 3:2" }).press("Enter");
  await panel.getByRole("combobox", { name: "Style preset" }).selectOption("Watercolor Painting");
  await panel.getByRole("textbox", { name: "Images per cell" }).fill("2");
  await panel.getByRole("combobox", { name: "Name files from" }).selectOption("subject");
  await panel.getByRole("textbox", { name: "Images per cell" }).press("ControlOrMeta+Enter");
  await expect(panel.getByRole("status")).toHaveText("Saved");
  await panel.getByRole("heading", { name: "Images" }).scrollIntoViewIfNeeded();
  await shot(page, "i01-settings");

  await panel.getByRole("button", { name: "Try row 1" }).press("Enter");
  await expect(panel.getByRole("img", { name: "Picture 2 of row 1" })).toBeVisible();
  await expect(panel.getByText(/Row 1 took .* All 6 rows/)).toBeVisible();
  await panel.getByRole("img", { name: "Picture 1 of row 1" }).scrollIntoViewIfNeeded();
  await shot(page, "i02-try-row");

  await rail(page, "Runs").click();
  await page.getByRole("button", { name: "Start a run…" }).click();
  const dialog = page.getByRole("dialog", { name: "Start a run" });
  await expect(dialog).toContainText("no chat model is needed");
  await expect(dialog).toContainText("the image model");
  await shot(page, "i03-start-run");
  await dialog.getByRole("button", { name: "Start the run" }).click();
  const header = page.getByRole("banner");
  await expect(header).toContainText("finished with errors", { timeout: 60_000 });
  const grid = page.getByRole("grid", { name: "Run rows" });
  await expect(grid.locator("img")).toHaveCount(5);
  await expect(grid).not.toContainText("files/");

  // Choosing another candidate in the run, after which there is nothing to accept.
  await page.locator('[role="gridcell"][aria-selected]').first().click();
  const cell = page.getByRole("group", { name: "Selected cell" });
  await expect(cell.getByRole("img", { name: "Picture of row 1, picture" })).toBeVisible();
  await expect(cell.getByRole("button", { name: /^Accept/ })).toBeVisible();
  await shot(page, "i04-run-inspector");
  await cell.getByRole("button", { name: "Use picture 2" }).press("Enter");
  await expect(cell).toContainText("A person chose this picture.");
  await expect(cell.getByRole("button", { name: /^Accept/ })).toHaveCount(0);
  await shot(page, "i05-chosen");

  // The gallery, by keyboard.
  await rail(page, "Gallery").click();
  const cards = page.getByRole("list", { name: "Pictures" }).locator("[data-card]");
  // The run's six rows, newest run first, then the row that was tried.
  await expect(cards).toHaveCount(7);
  await expect(cards.nth(0)).toHaveAccessibleName(/approved: picture chosen/);
  await expect(cards.nth(4)).toHaveAccessibleName(/failed/);
  await shot(page, "i06-gallery");

  await page.keyboard.press("l");
  await expect(cards.nth(0)).toBeFocused();
  await page.keyboard.press("l");
  await page.keyboard.press("a");
  await expect(cards.nth(1)).toHaveAccessibleName(/: approved$/);
  await page.keyboard.press("l");
  await page.keyboard.press("x");
  await expect(cards.nth(2)).toHaveAccessibleName(/: rejected$/);
  await page.keyboard.press("l");
  await page.keyboard.press("Space");
  await page.keyboard.press("l");
  await page.keyboard.press("l");
  await page.keyboard.press("Space");
  const selection = page.getByRole("group", { name: "Selection" });
  await expect(selection).toContainText("2 selected");
  await shot(page, "i07-selected");

  await selection.getByRole("button", { name: "Retry with the same seed" }).press("Enter");
  await expect(page.getByText("2 cells queued with the same seed.")).toBeVisible();
  await expect(cards.nth(3)).toHaveAccessibleName(/: unreviewed$/, { timeout: 30_000 });
  await expect(cards.nth(5)).toHaveAccessibleName(/: unreviewed$/, { timeout: 30_000 });

  // Large, its candidates on the arrows, and back to the card.
  await cards.nth(3).focus();
  await page.keyboard.press("Enter");
  const large = page.getByRole("dialog");
  await expect(large.getByRole("img", { name: /Picture 1 of row 4/ })).toBeVisible();
  await page.keyboard.press("ArrowRight");
  await expect(large.getByRole("img", { name: /Picture 2 of row 4/ })).toBeVisible();
  await shot(page, "i08-lightbox");
  await page.keyboard.press("a");
  await expect(large).toContainText("approved: picture chosen");
  await page.keyboard.press("Escape");
  await expect(large).toHaveCount(0);
  await expect(cards.nth(3)).toBeFocused();

  await page.keyboard.press("Space");
  await page.keyboard.press("h");
  await page.keyboard.press("Space");
  const zipped = page.waitForEvent("download");
  await selection.getByRole("button", { name: "Zip selected" }).press("Enter");
  const zip = await zipped;
  expect(zip.suggestedFilename()).toMatch(/\.zip$/);
  expect((await stat(await zip.path())).size).toBeGreaterThan(100);
  await page.keyboard.press("Escape");
  await expect(selection).toContainText("0 selected");

  // The filters, reached with "/".
  await page.keyboard.press("/");
  const show = page.getByRole("group", { name: "Show" });
  await expect(show.getByRole("button", { name: /^All/ })).toBeFocused();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(cards).toHaveCount(1);
  await expect(cards.first()).toHaveAccessibleName(/failed/);
  await shot(page, "i09-failed");
  await page.getByRole("button", { name: "Retry all failed (1)" }).press("Enter");
  await expect(page.getByText("1 cell queued.")).toBeVisible();

  await rail(page, "All images").click();
  await expect(page.getByRole("heading", { name: "All images" })).toBeVisible();
  await expect(cards).toHaveCount(7, { timeout: 30_000 });
  await expect(cards.first()).toContainText(PROJECT);
  await page.emulateMedia({ colorScheme: "dark" });
  await shot(page, "i10-all-images-dark");
  await page.emulateMedia({ colorScheme: "light" });
  const all = page.waitForEvent("download");
  await page.getByRole("button", { name: "Zip everything" }).press("Enter");
  expect((await all).suggestedFilename()).toMatch(/\.zip$/);
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the gallery says to use a computer (DESIGN §13)", async ({ page }) => {
    await signIn(page);
    await page.goto(`/projects/${projectId}/gallery`);
    await expect(page.getByText("Open on a computer to edit")).toBeVisible();
    await shot(page, "i11-phone");
  });
});
