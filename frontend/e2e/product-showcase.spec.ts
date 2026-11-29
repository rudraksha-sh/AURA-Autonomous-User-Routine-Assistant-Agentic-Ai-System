import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { mkdir } from "node:fs/promises";
import { join } from "node:path";

const evidence = join(process.cwd(), "..", "docs", "evidence");

test("public experience is responsive, themeable and screenshot-reviewed", async ({ page }) => {
  await mkdir(evidence, { recursive: true });
  for (const width of [1920, 1440, 1280, 1024, 820, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /Your goals\./ })).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(overflow, `Homepage horizontal overflow at ${width}px`).toBe(false);
    if (width === 1440) {
      await page.screenshot({ path: join(evidence, "aura-home-light-1440.png"), fullPage: true });
      const accessibility = await new AxeBuilder({ page }).analyze();
      expect(accessibility.violations.map(({ id, nodes }) => ({ id, nodes: nodes.map(({ target, html, failureSummary }) => ({ target, html, failureSummary })) }))).toEqual([]);
    }
    if (width === 390) await page.screenshot({ path: join(evidence, "aura-home-light-390.png"), fullPage: true });
  }

  await page.getByRole("button", { name: "Dark theme" }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.screenshot({ path: join(evidence, "aura-home-dark-1440.png"), fullPage: true });
  const darkAccessibility = await new AxeBuilder({ page }).analyze();
  expect(darkAccessibility.violations.map(({ id, impact, nodes }) => ({ id, impact, count: nodes.length }))).toEqual([]);
  await page.getByRole("button", { name: "Use system theme" }).click();
  await expect(page.getByRole("button", { name: "Use system theme" })).toHaveAttribute("aria-pressed", "true");

  await page.goto("/about");
  await expect(page.getByRole("heading", { name: /AURA — Autonomous User Routine Assistant/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Agent ecosystem" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Registered tool ecosystem" })).toBeVisible();
  const accessibility = await new AxeBuilder({ page }).analyze();
  expect(accessibility.violations, JSON.stringify(accessibility.violations.map(({ id, impact, nodes }) => ({ id, impact, count: nodes.length }))).slice(0, 1200)).toEqual([]);
  for (const width of [1440, 1024, 820, 390]) {
    await page.setViewportSize({ width, height: 900 });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(overflow, `About page horizontal overflow at ${width}px`).toBe(false);
    if (width === 1440) await page.screenshot({ path: join(evidence, "aura-about-light-1440.png"), fullPage: true });
    if (width === 390) await page.screenshot({ path: join(evidence, "aura-about-mobile-390.png"), fullPage: true });
  }
});
