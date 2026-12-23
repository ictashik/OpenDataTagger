/**
 * The graph view in a real browser (T45): wires dragged and removed save the
 * column, a node dragged saves only its place. Needs no machine and no run, and
 * deletes its project afterwards: the other journeys start from an empty server.
 * Synthetic data only.
 *
 * ODT_E2E_SHOTS=<folder> saves a screenshot of every step.
 */
import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { TOKEN } from "./settings";

const PROJECT = "Synthetic graph";
const CSV = "title,notes,language\nfirst synthetic title,a synthetic note,en\n";
const COLUMNS = [
  { name: "topic", prompt: "Name the topic of {title}.", context: ["title", "notes"] },
  {
    name: "urgent",
    prompt: "Is {notes} urgent?",
    type: "bool",
    context: ["notes", "topic"],
    condition: { field: "language", op: "==", value: "en" },
  },
  { name: "summary", prompt: "Sum up {notes}.", context: ["notes", "urgent"] },
];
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
    multipart: { file: { name: "notes.csv", mimeType: "text/csv", buffer: Buffer.from(CSV) } },
  });
  for (const column of COLUMNS) {
    await created(`/api/projects/${projectId}/columns`, { data: column });
  }
});

test.afterAll(async ({ request }) => {
  if (projectId) await request.delete(`/api/projects/${projectId}`, { headers: AUTHORIZED });
});

test.beforeEach(({ page, baseURL }) => {
  problems = [];
  page.on("pageerror", (error) => problems.push(`${page.url()}: ${error.message}`));
  page.on("console", (message) => {
    // React Flow's own warnings arrive as warnings; both are unwanted here.
    if (["error", "warning"].includes(message.type()) && !/Failed to load resource/.test(message.text()))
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

/** A dot of a node. Exact: a wire's own label says "context of" too. */
const handle = (page: Page, name: string) => page.getByLabel(name, { exact: true });
const node = (page: Page, name: string) => page.getByRole("group", { name: `Column ${name}` });
const wire = (page: Page, name: string) => page.getByRole("group", { name, exact: true });
/** Where the canvas has a node, in its own coordinates, whatever the zoom. */
const place = (of: Locator) => of.evaluate((element) => (element as HTMLElement).style.transform);

test("on a computer: wire, unwire, move and open columns from the graph", async ({ page }) => {
  await signIn(page);
  await page.goto(`/projects/${projectId}/columns`);
  await page.getByRole("navigation", { name: "Column views" }).getByRole("link", { name: "Graph" }).click();

  await expect(node(page, "summary")).toContainText("2 chosen");
  await expect(node(page, "urgent")).toContainText("only when language equals “en”");
  await expect(wire(page, "urgent is context of summary")).toBeAttached();
  await expect(wire(page, "language decides whether urgent runs")).toBeAttached();
  await shot(page, "g01-graph");
  await page.emulateMedia({ colorScheme: "dark" });
  await shot(page, "g01-graph-dark");
  await page.emulateMedia({ colorScheme: "light" });

  // Drag a wire from a data column to a column's context: a new version.
  await handle(page, "Wire from title").dragTo(handle(page, "Context of summary"));
  const said = page.getByRole("status").filter({ hasText: "summary" });
  await expect(said).toContainText("summary is now given title. Saved as a new version.");
  await expect(node(page, "summary")).toContainText("version 2");
  await expect(wire(page, "title is context of summary")).toBeAttached();

  // A later column may not feed an earlier one: nothing changes.
  await handle(page, "Wire from summary").dragTo(handle(page, "Context of topic"));
  await expect(node(page, "topic")).toContainText("version 1");

  // Delete after a Shift-drag over everything cuts nothing: a box would have
  // picked every wire of the columns in it.
  const canvas = (await page.getByTestId("rf__wrapper").boundingBox())!;
  await page.keyboard.down("Shift");
  await page.mouse.move(canvas.x + 5, canvas.y + 5);
  await page.mouse.down();
  await page.mouse.move(canvas.x + canvas.width - 90, canvas.y + canvas.height - 30, { steps: 10 });
  await page.mouse.up();
  await page.keyboard.up("Shift");
  await page.keyboard.press("Delete");
  await expect(wire(page, "notes is context of summary")).toBeAttached();
  await expect(said).toContainText("summary is now given title.");
  // The drag panned the canvas instead.
  await page.getByRole("button", { name: "Fit View" }).click();

  // Select a wire with the keyboard and remove it with its button.
  await wire(page, "title is context of summary").focus();
  await page.keyboard.press("Enter");
  const remove = page.getByRole("button", { name: "Remove wire: title is context of summary" });
  await expect(remove).toBeVisible();
  await shot(page, "g02-wire-selected");
  await remove.click();
  await expect(node(page, "summary")).toContainText("version 3");
  await expect(wire(page, "title is context of summary")).not.toBeAttached();

  // A condition wire, then Delete on it, then Undo.
  await handle(page, "Wire from urgent").dragTo(handle(page, "Condition of summary"));
  await expect(node(page, "summary")).toContainText("only when urgent is not empty");
  await wire(page, "urgent decides whether summary runs").focus();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Delete");
  await expect(node(page, "summary")).toContainText("version 5");
  await expect(node(page, "summary")).not.toContainText("only when");
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(node(page, "summary")).toContainText("only when urgent is not empty");
  await expect(node(page, "summary")).toContainText("version 6");

  // Moving a node keeps its place across a reload and makes no version.
  const before = await place(node(page, "topic"));
  const box = (await node(page, "topic").boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + 12);
  await page.mouse.down();
  const saved = page.waitForResponse((r) => r.request().method() === "PUT" && r.status() === 204);
  await page.mouse.move(box.x + box.width / 2 + 40, box.y + 190, { steps: 8 });
  await page.mouse.up();
  await saved;
  const after = await place(node(page, "topic"));
  expect(after).not.toBe(before);
  await page.reload();
  await expect(node(page, "topic")).toContainText("version 1");
  expect(await place(node(page, "topic"))).toBe(after);
  await shot(page, "g03-moved");

  // Clicking a node opens its column in the list view; the switch comes back.
  await node(page, "urgent").getByText("Yes or no").click();
  await expect(page).toHaveURL(/\/columns\?column=/);
  await expect(page.getByRole("textbox", { name: "Name", exact: true })).toHaveValue("urgent");
  await shot(page, "g04-editor-from-node");
  await page.getByRole("navigation", { name: "Column views" }).getByRole("link", { name: "Graph" }).click();
  await expect(node(page, "urgent")).toBeVisible();
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the graph says to use a computer (DESIGN §13)", async ({ page }) => {
    await signIn(page);
    await page.goto(`/projects/${projectId}/columns/graph`);
    await expect(page.getByText("Open on a computer to edit")).toBeVisible();
    await shot(page, "g05-phone");
  });
});
