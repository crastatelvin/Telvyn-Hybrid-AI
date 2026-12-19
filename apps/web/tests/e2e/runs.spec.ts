import { test, expect } from "@playwright/test";

test("login → chat → documents → runs", async ({ page }) => {
  // Navigate to login
  await page.goto("/login");

  // Wait for the login form to be ready
  await page.waitForSelector('input#email');

  // Fill in credentials
  await page.fill('input#email', "e2e-d5baaa565e95@example.com");
  await page.fill('input#password', "CorrectHorse9!");
  await page.click('button[type="submit"]');

  // Should redirect to chat
  await expect(page).toHaveURL(/.*\/chat/);

  // Navigate to documents
  await page.click('a[href="/documents"]');
  await expect(page).toHaveURL(/.*\/documents/);

  // Navigate to agent runs
  await page.click('a[href="/runs"]');
  await expect(page).toHaveURL(/.*\/runs/);

  // Page should render without errors
  await expect(page.locator("h1")).toContainText("Agent Runs");
});
