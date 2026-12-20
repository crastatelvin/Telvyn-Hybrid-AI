import { chromium } from "@playwright/test";

const base = process.env.SHOT_BASE_URL ?? "http://localhost:3000";
const outDir = process.env.SHOT_OUT_DIR ?? "../../docs/screenshots";

const views = [
  { name: "landing-hero", path: "/", viewport: { width: 1440, height: 900 }, fullPage: false },
  { name: "landing-platform", path: "/#platform", viewport: { width: 1440, height: 900 }, fullPage: false },
  { name: "landing-security", path: "/#security", viewport: { width: 1440, height: 900 }, fullPage: false },
  { name: "landing-selfhost", path: "/#selfhost", viewport: { width: 1440, height: 900 }, fullPage: false },
  { name: "landing-desktop", path: "/", viewport: { width: 1440, height: 900 }, fullPage: true },
  { name: "landing-mobile", path: "/", viewport: { width: 390, height: 844 }, fullPage: true },
  { name: "login-desktop", path: "/login", viewport: { width: 1440, height: 900 }, fullPage: false },
];

async function settle(page) {
  // Trigger whileInView animations by walking the page, then return to the top.
  await page.evaluate(async () => {
    const step = Math.round(window.innerHeight * 0.5);
    for (let y = 0; y <= document.body.scrollHeight; y += step) {
      window.scrollTo(0, y);
      await new Promise((resolve) => setTimeout(resolve, 420));
    }
    window.scrollTo(0, 0);
    // Force-reveal anything the observer missed so the capture is deterministic.
    document.querySelectorAll("[style]").forEach((el) => {
      if (el.style.opacity === "0") {
        el.style.opacity = "1";
        el.style.filter = "none";
        el.style.transform = "none";
      }
    });
  });
  await page.waitForTimeout(1200);
}

const browser = await chromium.launch();
for (const view of views) {
  const page = await browser.newPage({ viewport: view.viewport, deviceScaleFactor: 1 });
  await page.goto(`${base}${view.path}`, { waitUntil: "load", timeout: 60000 });
  // The landing page waits for /auth/me before rendering; wait for real content
  // so hash anchors exist before we scroll to them.
  if (view.path.startsWith("/#")) {
    await page.waitForSelector("h1", { timeout: 60000 });
    await page.waitForSelector(`#${view.path.split("#")[1]}`, { state: "attached", timeout: 60000 });
  } else if (view.path === "/") {
    await page.waitForSelector("h1", { timeout: 60000 });
  } else {
    await page.waitForSelector("form", { timeout: 60000 });
  }
  await page.waitForTimeout(1500);
  // Hide the Next.js dev indicator and disable smooth scrolling for deterministic captures.
  await page.addStyleTag({
    content: "nextjs-portal { display: none !important; } html, body { scroll-behavior: auto !important; }",
  });
  await settle(page);
  if (view.path.includes("#")) {
    // Re-anchor after the scroll pass (direct scroll, no smooth animation).
    const anchor = view.path.split("#")[1];
    const offset = await page.evaluate((id) => {
      const el = document.getElementById(id);
      if (!el) return null;
      const target = Math.max(0, el.getBoundingClientRect().top + window.scrollY - 96);
      window.scrollTo(0, target);
      document.documentElement.scrollTop = target;
      return Math.round(window.scrollY);
    }, anchor);
    console.log(`  anchored #${anchor} at y=${offset}`);
    await page.waitForTimeout(1000);
  }
  await page.screenshot({ path: `${outDir}/${view.name}.png`, fullPage: view.fullPage });
  console.log(`captured ${view.name}`);
  await page.close();
}
await browser.close();
