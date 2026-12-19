import { chromium } from "@playwright/test";

const base = process.env.SHOT_BASE_URL ?? "http://localhost:3000";
const outDir = process.env.SHOT_OUT_DIR ?? "../../docs/screenshots";

const views = [
  { name: "app-chat", path: "/chat", fullPage: false },
  { name: "app-documents", path: "/documents", fullPage: false },
  { name: "app-runs", path: "/runs", fullPage: false },
  { name: "app-providers", path: "/settings/providers", fullPage: false },
  { name: "app-usage", path: "/usage", fullPage: false },
];

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
await page.addInitScript(() => {
  // Hide the Next.js dev indicator.
  const style = document.createElement("style");
  style.textContent = "nextjs-portal { display: none !important; }";
  document.addEventListener("DOMContentLoaded", () => document.head.appendChild(style));
});

// Log in once through the real form.
await page.goto(`${base}/login`, { waitUntil: "load", timeout: 60000 });
await page.waitForSelector("input#email");
await page.fill("input#email", "ada@telvyn.dev");
await page.fill("input#password", "CorrectHorse9!");
await page.click('button[type="submit"]');
await page.waitForURL(/\/chat/, { timeout: 30000 });
console.log("logged in");

for (const view of views) {
  await page.goto(`${base}${view.path}`, { waitUntil: "load", timeout: 60000 });
  await page.waitForTimeout(2200);
  await page.screenshot({ path: `${outDir}/${view.name}.png`, fullPage: view.fullPage });
  console.log(`captured ${view.name}`);
}
await browser.close();
