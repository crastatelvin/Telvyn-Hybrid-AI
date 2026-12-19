import { test, expect } from "@playwright/test";

const EMAIL = `e2e-${Date.now()}@example.com`;

test("register → login → chat → documents → runs", async ({ page }) => {
  // Navigate to login
  await page.goto("/login");

  // Wait for the login form to be ready
  await page.waitForSelector('input#email');

  // Register a fresh account to avoid rate limiting on known accounts
  await page.waitForSelector('button[role="tab"]:has-text("Create account")', {
    timeout: 15000,
  });
  await page.click('button[role="tab"]:has-text("Create account")');
  await page.waitForSelector('input#name');
  await page.fill('input#name', "E2E Test");
  await page.fill('input#email', EMAIL);
  await page.fill('input#password', "CorrectHorse9!");
  await page.click('button[type="submit"]');

  // Wait for either redirect to /chat or an error alert (registration may take several seconds on cold start)
  await page.waitForTimeout(10000);

  const alertText = await page.locator("[role=alert]").innerText().catch(() => "");
  const url = new URL(page.url());

  if (!url.pathname.startsWith("/chat")) {
    throw new Error(
      `Registration/login failed - still on ${page.url()}. Alert: ${alertText.slice(0, 500)}`,
    );
  }

  // Navigate to documents
  await page.click('a[href="/documents"]');
  await expect(page).toHaveURL(/.*\/documents/);

  // Navigate to agent runs
  await page.click('a[href="/runs"]');
  await expect(page).toHaveURL(/.*\/runs/);

  // Page should render without errors
  await expect(page.locator("h1")).toContainText("Agent Runs");
});
