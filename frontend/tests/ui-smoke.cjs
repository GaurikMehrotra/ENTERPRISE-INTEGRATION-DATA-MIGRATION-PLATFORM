// UI end-to-end smoke test (Playwright, headless Chromium) against a running stack:
//   web (next start, :3000) + API (:8000) + worker + demo systems.
// Registers a new user, onboards a demo organization, opens every screen and checks that it renders a
// heading with no error banner and no browser console errors, then runs the CSV → CRM job from the UI
// and waits for it to finish. Exit code 0 = pass.
//   node frontend/tests/ui-smoke.cjs            (EIP_WEB_URL overrides http://localhost:3000)
const { chromium } = require("playwright");

const WEB = process.env.EIP_WEB_URL || "http://localhost:3000";
const PAGES = ["dashboard", "jobs", "records", "quarantine", "dead-letters", "replay", "conflicts", "reconciliation",
  "health", "connectors", "connectors/new", "mappings", "mappings/new", "entities", "webhooks", "credentials",
  "audit", "members", "settings", "demo"];

const failures = [];
const check = (ok, msg) => { if (!ok) failures.push(msg); console.log(`${ok ? "ok  " : "FAIL"} ${msg}`); };

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
  const consoleErrors = [];
  page.on("console", (m) => {
    if (m.type() !== "error") return;
    // Before sign-in the app probes for an existing session; that 401 on /login or /register is expected.
    if (/\/(login|register)$/.test(new URL(page.url()).pathname) && /status of 401/.test(m.text())) return;
    consoleErrors.push(`[${page.url()}] ${m.text().slice(0, 200)}`);
  });
  page.on("pageerror", (e) => consoleErrors.push(`[${page.url()}] ${e.message.slice(0, 200)}`));
  try {
    // Register and onboard with demo data.
    await page.goto(`${WEB}/register`);
    await page.fill("input[type=email]", `ui-${Date.now()}@example.com`);
    for (const x of await page.$$("input[type=password]")) await x.fill("Sup3rSecret!x");
    for (const x of await page.$$("input[type=text], input:not([type])")) await x.fill("UI Tester");
    await page.click("button[type=submit]");
    await page.waitForURL(/onboarding|dashboard/, { timeout: 15000 });
    check(true, `registered → ${new URL(page.url()).pathname}`);
    if (page.url().includes("onboarding")) {
      const inputs = await page.$$("input[type=text], input:not([type])");
      await inputs[0].fill("UI Test Org");
      const demo = await page.$("input[type=checkbox]");
      if (demo) await demo.check();
      await page.click("button[type=submit]");
      await page.waitForURL(/\/(demo|dashboard)/, { timeout: 30000 });
    }
    check(/\/(demo|dashboard)/.test(page.url()), `onboarded → ${new URL(page.url()).pathname}`);

    for (const p of PAGES) {
      await page.goto(`${WEB}/${p}`);
      await page.waitForLoadState("networkidle");
      const h1 = (await page.textContent("h1").catch(() => null)) || "";
      const alerts = await page.$$eval("[role=alert]", (es) => es.map((e) => e.textContent.trim()).filter(Boolean));
      check(h1.trim().length > 0 && alerts.length === 0,
        `/${p} renders "${h1.trim()}"${alerts.length ? " ALERT: " + alerts.join(" / ") : ""}`);
    }

    // Detail page reached by navigation: the mapping editor previews a live sample.
    await page.goto(`${WEB}/mappings`);
    await page.waitForLoadState("networkidle");
    const ml = await page.$('a[href^="/mappings/"]:not([href$="/new"])');
    check(!!ml, "mapping list links to an editor");
    if (ml) {
      await ml.click();
      await page.waitForSelector("text=Preview on live sample", { timeout: 15000 });
      await page.click("text=Preview on live sample");
      await page.waitForFunction(
        () => [...document.querySelectorAll("h2")].some((h) => h.textContent.startsWith("Preview")),
        null, { timeout: 20000 });
      check(true, "mapping editor previews a live sample");
    }

    // Run the CSV → CRM job from the guided demo page and wait for a terminal status.
    await page.goto(`${WEB}/demo`);
    await page.click("text=Run CSV → CRM job");
    await page.click("text=Start job");
    await page.waitForURL(/\/jobs\/[0-9a-f-]{36}/, { timeout: 15000 });
    // The job's own status badge sits in the page header next to the <h1> (batch rows have badges too).
    const headerText = () => page.evaluate(() => document.querySelector("h1")?.parentElement?.innerText || "");
    const done = await page.waitForFunction(
      () => /partially[ _]completed|\bcompleted\b|\bfailed\b|\bcancelled\b/i.test(
        document.querySelector("h1")?.parentElement?.innerText || ""),
      null, { timeout: 120000 }).then(() => true, () => false);
    const header = (await headerText()).replace(/\s+/g, " ");
    check(done && /completed/i.test(header) && !/failed/i.test(header),
      `CSV job started from the UI finishes (header: "${header.slice(0, 80)}")`);
  } catch (e) {
    check(false, `unexpected error: ${e.message.split("\n")[0]}`);
  } finally {
    check(consoleErrors.length === 0, `no browser console errors (${consoleErrors.length})`);
    consoleErrors.slice(0, 10).forEach((e) => console.log("   ", e));
    await browser.close();
  }
  console.log(failures.length ? `\n${failures.length} UI check(s) failed` : "\nAll UI checks passed");
  process.exit(failures.length ? 1 : 0);
})();
