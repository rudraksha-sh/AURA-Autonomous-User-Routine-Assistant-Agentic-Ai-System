import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { mkdir } from "node:fs/promises";
import { join } from "node:path";

const password = "Browser-Test#12345";
const evidence = join(process.cwd(), "..", "docs", "evidence");

async function createSession(page: Page) {
  const email = `visual-${randomUUID()}@example.com`;
  await page.goto("/register");
  await page.getByLabel("Name", { exact: true }).fill("Visual review");
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel(/confirm password/i).fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/verify-email/);
  const response = await page.request.get("/api/e2e/verification-code", { params: { email } });
  const { code } = await response.json() as { code: string };
  await page.getByLabel("Code digit 1").fill(code[0]);
  await page.getByLabel("Code digit 2").pressSequentially(code.slice(1));
  await page.getByRole("button", { name: "Verify email" }).click();
  await expect(page.getByRole("status")).toContainText("Your email is verified");
  await page.getByRole("link", { name: "Go to sign in" }).click();
  await expect(page).toHaveURL(/\/login(?:\?|$)/);
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Log out" })).toBeVisible();
}

test(`authenticated workspaces render in ${process.env.AURA_VISUAL_THEME ?? "light"} theme without viewport overflow`, async ({ page }) => {
  test.setTimeout(120_000);
  const theme = process.env.AURA_VISUAL_THEME === "dark" ? "dark" : "light";
  await mkdir(evidence, { recursive: true });
  await page.route("**/api/profile/theme", (route) => route.fulfill({ json: { theme: "system" } }));
  await page.route("**/api/profile/appearance", async (route) => {
    const request = route.request();
    const payload = request.method() === "PUT" ? await request.postDataJSON() as Record<string, unknown> : {};
    const accessToken = request.headers().authorization?.replace(/^Bearer\s+/i, "") ?? "";
    await route.fulfill({ json: { theme: "system", accent_color: "blue", density: "comfortable", font_size: "medium", ...payload, access_token: accessToken } });
  });
  await createSession(page);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/goals");
  await page.getByLabel("Title", { exact: true }).fill("Visual review goal");
  const creation = page.waitForResponse((response) => response.url().endsWith("/api/goals") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Create goal" }).click();
  const created = await creation;
  expect(created.ok()).toBe(true);
  const { id } = await created.json() as { id: number };
  const routes = ["/dashboard", "/goals", `/goals/${id}`, "/tasks", "/planner", "/planner/daily", "/planner/execution", "/planner/workflows", "/artifacts", "/approvals", "/settings", "/about"];

  if (theme === "dark") await page.getByRole("button", { name: "Dark theme" }).click();
  else await page.getByRole("button", { name: "Light theme" }).click();
  if (theme === "dark") await expect(page.locator("html")).toHaveClass(/dark/);
  else await expect(page.locator("html")).not.toHaveClass(/dark/);
  for (const route of routes) {
      await page.setViewportSize({ width: 1440, height: 1000 });
      await page.goto(route);
      expect(new URL(page.url()).pathname, `route should remain ${route}`).toBe(route);
      await expect(page.locator("main")).toBeVisible();
      await expect(page.locator("main").getByRole("heading").first(), `heading should render on ${route}`).toBeVisible();
      if (route === "/settings") {
        await expect(page.getByText("Loading account settings...")).toHaveCount(0, { timeout: 10_000 });
        await page.getByRole("tab", { name: "Integrations" }).click();
        await expect(page.getByRole("heading", { name: "Google integrations" })).toBeVisible();
      }
      const themeState = await page.evaluate(() => ({ className: document.documentElement.className, stored: localStorage.getItem("aura_theme") }));
      expect(theme === "dark" ? themeState.className.includes("dark") : !themeState.className.includes("dark"), `${theme} theme should persist on ${route}; state=${JSON.stringify(themeState)}`).toBe(true);
      await page.screenshot({ path: join(evidence, `workspace-${route.replaceAll("/", "-").replace(/^-/, "home")}-${theme}-1440.png`), fullPage: true });
      for (const width of [1280, 1024, 820, 390]) {
        await page.setViewportSize({ width, height: width < 500 ? 844 : 900 });
        const layout = await page.evaluate(() => ({
          width: document.documentElement.scrollWidth,
          offenders: Array.from(document.querySelectorAll<HTMLElement>("body *"))
            .map((element) => ({ tag: element.tagName, text: element.innerText?.slice(0, 32), className: String(element.className).slice(0, 64), right: Math.round(element.getBoundingClientRect().right), elementWidth: Math.round(element.getBoundingClientRect().width) }))
            .filter((element) => element.right > window.innerWidth + 1)
            .sort((left, right) => right.right - left.right)
            .slice(0, 6),
        }));
        expect(layout.width, `${route} ${theme} at ${width}px: ${JSON.stringify(layout.offenders)}`).toBeLessThanOrEqual(width);
      }
      await page.screenshot({ path: join(evidence, `workspace-${route.replaceAll("/", "-").replace(/^-/, "home")}-${theme}-390.png`), fullPage: true });
  }
});
