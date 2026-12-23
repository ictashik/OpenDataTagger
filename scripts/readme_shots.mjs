/**
 * The browser half of readme_shots.py, which starts the servers and runs this.
 *
 * ODT_SHOTS_JOB is {url, out, shots: [{name, path, see, width, height, scale,
 * mobile, cell}]}; ODT_SHOTS_TOKEN signs in. Each shot is taken light and dark,
 * as <out>/<name>-<theme>.png. ODT_SHOTS_CHROMIUM names another Chromium.
 */
import { createRequire } from "node:module";

const require = createRequire(new URL("../web/package.json", import.meta.url));
const { chromium } = require("@playwright/test");

const { url, out, shots } = JSON.parse(process.env.ODT_SHOTS_JOB);
const token = process.env.ODT_SHOTS_TOKEN;
const executablePath = process.env.ODT_SHOTS_CHROMIUM;

const browser = await chromium.launch(executablePath ? { executablePath } : {});
const problems = [];
try {
  for (const shot of shots) {
    for (const theme of ["light", "dark"]) {
      const context = await browser.newContext({
        baseURL: url,
        colorScheme: theme,
        viewport: { width: shot.width, height: shot.height },
        deviceScaleFactor: shot.scale,
        isMobile: Boolean(shot.mobile),
        hasTouch: Boolean(shot.mobile),
      });
      const login = await context.request.post("/api/auth/login", { data: { token } });
      if (!login.ok()) throw new Error(`could not sign in: ${login.status()}`);
      const page = await context.newPage();
      page.on("pageerror", (error) => problems.push(`${shot.name}: ${error.message}`));
      await page.goto(shot.path);
      await page.getByText(shot.see).first().waitFor({ timeout: 20_000 });
      if (shot.cell) {
        // Opens the inspector, which says who answered and at what cost.
        await page.getByRole("gridcell").filter({ hasText: shot.cell }).first().click();
        await page.getByText("tokens").first().waitFor();
      }
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(1200);
      await page.screenshot({ path: `${out}/${shot.name}-${theme}.png`, animations: "disabled" });
      await context.close();
    }
  }
} finally {
  await browser.close();
}
if (problems.length) {
  console.error(problems.join("\n"));
  process.exit(1);
}
