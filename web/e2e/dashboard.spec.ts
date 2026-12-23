/** Runs in CI against the real stack, after the demo agent has recorded three versions. */
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const readKey = process.env.AFR_READ_KEY ?? "";

async function signIn(page: Page, address: string) {
  await page.goto(address);
  await page.getByLabel("Read key").fill(readKey);
  await page.getByRole("button", { name: "Open dashboard" }).click();
}

async function checkPage(page: Page, name: string) {
  const { violations } = await new AxeBuilder({ page }).analyze();
  expect(violations.map((item) => `${item.id}: ${item.help}`)).toEqual([]);
  await page.screenshot({ path: `screenshots/${name}.png` });
}

test("a wrong key is refused", async ({ page }) => {
  await page.goto("/");
  await checkPage(page, "sign-in");
  await page.getByLabel("Read key").fill("not-the-right-key");
  await page.getByRole("button", { name: "Open dashboard" }).click();
  await expect(page.getByRole("alert")).toContainText("did not accept that key");
});

test("find a looping run and inspect the repeated step", async ({ page }) => {
  await signIn(page, "/#/runs?agent=support-desk&version=2.0.0");
  await page.getByLabel("Only runs with findings").check();
  await expect(page).toHaveURL(/flagged=true/);
  await expect(page.getByRole("table")).toBeVisible();
  await checkPage(page, "runs");

  await page.getByRole("table").getByRole("link").first().click();
  await expect(page.getByRole("heading", { name: "Findings" })).toBeVisible();
  const step = page.getByRole("button", { name: /tool finding/ }).first();
  await step.focus();
  await page.keyboard.press("Enter");
  await expect(step).toHaveAttribute("aria-expanded", "true");
  await checkPage(page, "run");
});

test("the worse version is shown as blocked", async ({ page }) => {
  await signIn(page, "/#/compare?agent=support-desk&baseline=1.0.0&candidate=2.0.0");
  await expect(page.getByRole("heading", { name: "Blocked: 2.0.0 is worse than the limits allow" })).toBeVisible();
  await checkPage(page, "compare-blocked");
});

test("the equivalent version is shown as passed", async ({ page }) => {
  await signIn(page, "/#/compare?agent=support-desk&baseline=1.0.0&candidate=1.1.0");
  await expect(page.getByRole("heading", { name: /^Passed: 1\.1\.0/ })).toBeVisible();
  await checkPage(page, "compare-passed");
});

test("nothing scrolls sideways on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 780 });
  await signIn(page, "/#/runs");
  await expect(page.getByRole("table")).toBeVisible();
  const width = () => page.evaluate(() => document.documentElement.scrollWidth);
  expect(await width()).toBeLessThanOrEqual(360);
  await checkPage(page, "runs-phone");
  await page.goto("/#/compare?agent=support-desk&baseline=1.0.0&candidate=2.0.0");
  await expect(page.getByRole("table")).toBeVisible();
  expect(await width()).toBeLessThanOrEqual(360);
});
