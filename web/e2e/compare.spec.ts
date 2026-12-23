/**
 * Comparing image models in the Arena (T42, §16 D11): pick an image column and
 * two models, run a few rows, and see the pictures side by side, with the
 * column left as it was. Against `odt serve` and the fake image server: the
 * pictures are made-up shapes. Deletes its project and host afterwards.
 *
 * ODT_E2E_SHOTS=<folder> saves a screenshot of every step.
 */
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { IMAGE_MACHINE, TOKEN } from "./settings";

const PROJECT = "Synthetic comparison";
const HOST = "painter";
const CSV = [
  "subject",
  "a red kite over a field",
  "a blue boat on still water",
  "a green bicycle by a wall",
  "a yellow lamp on a desk",
].join("\n");
const SETTINGS = { model: "fake/pictures", width: 768, height: 512, steps: 4 };
const AUTHORIZED = { Authorization: `Bearer ${TOKEN}` };

test.describe.configure({ mode: "serial" });

let projectId = "";
let hostId = "";

/** Console errors, crashes and requests that leave the server: none are wanted. */
let problems: string[] = [];

async function send(request: APIRequestContext, url: string, options = {}) {
  const response = await request.post(url, { ...options, headers: AUTHORIZED });
  expect(response.ok(), `${url}: ${await response.text()}`).toBeTruthy();
  return (await response.json()) as { id: string };
}

test.beforeAll(async ({ request }) => {
  hostId = (
    await send(request, "/api/hosts", {
      data: { name: HOST, kind: "sd", base_url: IMAGE_MACHINE, max_concurrency: 1 },
    })
  ).id;
  await send(request, `/api/hosts/${hostId}/probe`);
  projectId = (await send(request, "/api/projects", { data: { name: PROJECT } })).id;
  await send(request, `/api/projects/${projectId}/dataset`, {
    multipart: { file: { name: "things.csv", mimeType: "text/csv", buffer: Buffer.from(CSV) } },
  });
  await send(request, `/api/projects/${projectId}/columns`, {
    data: {
      name: "picture",
      prompt: "{subject}",
      explain: false,
      extra: { image: SETTINGS },
    },
  });
});

test.afterAll(async ({ request }) => {
  if (projectId) await request.delete(`/api/projects/${projectId}`, { headers: AUTHORIZED });
  if (hostId) await request.delete(`/api/hosts/${hostId}`, { headers: AUTHORIZED });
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

test("on a computer: two image models on the same rows, side by side", async ({
  page,
  request,
}) => {
  const columns = async () =>
    (await request.get(`/api/projects/${projectId}/columns`, { headers: AUTHORIZED })).json();
  const before = await columns();

  await signIn(page);
  await page.goto(`/projects/${projectId}/arena`);
  const form = page.getByRole("form", { name: "New comparison" });
  await expect(form.getByRole("checkbox", { name: "fake/pictures" })).toBeChecked();
  await expect(form.getByRole("checkbox", { name: "fake/sketches" })).toBeChecked();
  await expect(form).toContainText("2 models on 3 rows: 6 pictures");
  await shot(page, "c01-new-comparison");
  await form.getByRole("spinbutton", { name: "Rows to compare" }).press("Enter");

  await expect(page.getByText("2 models on 3 rows · finished")).toBeVisible({ timeout: 60_000 });
  const rows = page.getByRole("table", { name: "Answers by row" });
  await expect(rows.getByRole("img")).toHaveCount(6);
  // Which three of the four rows are compared is the server's draw.
  const first = rows.getByRole("button", { name: /^\d+$/ }).first();
  const number = (await first.innerText()).trim();
  await expect(rows.getByRole("img", { name: `Row ${number}, fake/sketches` })).toBeVisible();
  await expect(rows).not.toContainText("files/");
  await expect(page.getByRole("button", { name: "Use this model" })).toHaveCount(0);
  await shot(page, "c02-side-by-side");

  await first.press("Enter");
  const large = rows.getByRole("img", { name: `Row ${number}, fake/pictures, large` });
  await large.scrollIntoViewIfNeeded();
  await expect(large).toBeVisible();
  await shot(page, "c03-row-large");

  // The column is what it was: no new version, no other model.
  expect(await columns()).toEqual(before);
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the arena says to use a computer (DESIGN §13)", async ({ page }) => {
    await signIn(page);
    await page.goto(`/projects/${projectId}/arena`);
    await expect(page.getByText("Open on a computer to edit")).toBeVisible();
    await shot(page, "c04-phone");
  });
});
