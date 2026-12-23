/**
 * The exit test of T35, in a browser: label five rows, run two contenders and
 * use the winner. Against the `odt serve` of the other end-to-end tests, with
 * two fake Ollama servers of its own whose answers are fixed, so that one of
 * them wins. Synthetic data only.
 *
 * Named to run after job.spec.ts, which starts from an empty server.
 */
import { spawn, type ChildProcess } from "node:child_process";
import { expect, test } from "@playwright/test";
import { TOKEN } from "./settings";

const ROWS = 12;
const CSV = ["note", ...Array.from({ length: ROWS }, (_, i) => `synthetic note ${i + 1}`)].join("\n");
/** Each contender's one answer: with four "yes" labels of five, one is far better. */
const MODELS = { "often-right:7b": "yes", "often-wrong:1b": "no" };

const machines: { process: ChildProcess; url: string }[] = [];

function fakeMachine(model: string, answer: string): Promise<{ process: ChildProcess; url: string }> {
  const child = spawn(
    "uv",
    [
      ..."run --locked --project .. python -m odt.testing.fake_server --port 0 --model".split(" "),
      model,
      "--reply",
      `${model}=${JSON.stringify({ answer })}`,
    ],
    { stdio: ["ignore", "pipe", "inherit"] },
  );
  return new Promise((resolve, reject) => {
    child.stdout.once("data", (data) => resolve({ process: child, url: String(data).trim() }));
    child.once("error", reject);
    child.once("exit", (code) => reject(new Error(`the fake server stopped (${code})`)));
  });
}

test.beforeAll(async () => {
  for (const [model, answer] of Object.entries(MODELS))
    machines.push(await fakeMachine(model, answer));
});

test.afterAll(() => {
  for (const machine of machines) machine.process.kill("SIGTERM");
});

test("five labels, two contenders, the winner used", async ({ page, baseURL }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") problems.push(message.text());
  });
  page.on("request", (request) => {
    if (new URL(request.url()).origin !== baseURL) problems.push(`another origin: ${request.url()}`);
  });

  // The project, its data and the machines come through the API: job.spec.ts
  // covers those screens.
  const headers = { Authorization: `Bearer ${TOKEN}` };
  const post = async (path: string, options: object = {}) => {
    const response = await page.request.post(path, { headers, ...options });
    expect(response.ok(), `POST ${path}: ${await response.text()}`).toBe(true);
    return response.json();
  };
  for (const [index, machine] of machines.entries()) {
    const host = await post("/api/hosts", {
      data: { name: `trust-${index}`, kind: "ollama", base_url: machine.url },
    });
    await post(`/api/hosts/${host.id}/probe`);
  }
  const project = await post("/api/projects", { data: { name: "Trust", mode: "text" } });
  await post(`/api/projects/${project.id}/dataset`, {
    multipart: { file: { name: "notes.csv", mimeType: "text/csv", buffer: Buffer.from(CSV) } },
  });
  await post(`/api/projects/${project.id}/columns`, {
    data: { name: "keep", prompt: "Keep this note?", type: "bool", explain: false },
  });

  await page.goto("/login");
  await page.getByLabel("Admin token").fill(TOKEN);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).not.toHaveURL(/\/login/);

  await page.goto(`/projects/${project.id}/gold`);
  for (const [done, key] of [..."yyyyn"].entries()) {
    await expect(page.getByText(`${done} of ${ROWS} rows labelled`)).toBeVisible();
    await page.keyboard.press(key);
  }
  await expect(page.getByText(`5 of ${ROWS} rows labelled`)).toBeVisible();

  await page.getByRole("link", { name: "Compare models" }).click();
  const form = page.getByRole("form", { name: "New comparison" });
  await expect(form.getByRole("radio", { name: "All 5 labelled rows" })).toBeChecked();
  // Other tests' machines may still be listed: choose the two of this one.
  for (const box of await form.getByRole("checkbox").all()) await box.uncheck();
  for (const model of Object.keys(MODELS))
    await form.getByRole("checkbox", { name: model }).check();
  await form.getByRole("button", { name: "Start the comparison" }).click();

  const contenders = page.getByRole("table", { name: "Contenders" });
  const best = contenders.getByRole("row").nth(1);
  await expect(best).toContainText("best score", { timeout: 30_000 });
  await expect(best).toContainText("often-right:7b");
  await expect(best).toContainText("80.0%");
  await expect(contenders.getByRole("row").nth(2)).toContainText("20.0%");

  await best.getByRole("button", { name: "Use this model" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("checkbox", { name: "often-right:7b" })).toBeChecked();
  await expect(dialog.getByRole("checkbox", { name: "often-wrong:1b" })).not.toBeChecked();
  await dialog.getByRole("button", { name: "Start the run" }).click();

  await expect(page).toHaveURL(/\/runs\//);
  const header = page.getByRole("banner");
  await expect(header).toContainText(`${ROWS} / ${ROWS} cells`, { timeout: 30_000 });
  await expect(header).toContainText("finished");
  expect(problems).toEqual([]);
});
