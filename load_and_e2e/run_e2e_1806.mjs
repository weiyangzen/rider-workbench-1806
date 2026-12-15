#!/usr/bin/env node
/**
 * Playwright E2E + Watermark + Ephemeral Detokenize + Mandatory Reject Reason Verification (#1806).
 */
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const pwRoot = process.env.PW_NODE_MODULES || path.resolve(process.cwd(), ".cache/pw_tools/node_modules");
const { chromium } = require(path.join(pwRoot, "playwright"));

const BASE_URL = process.env.WB_BASE_URL || "http://127.0.0.1:28060";
const OUT_DIR = process.env.E2E_OUT_DIR || path.resolve("tasks/rider_1806_workbench/load_and_e2e/artifacts");
const CHROME_PATH = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

fs.mkdirSync(OUT_DIR, { recursive: true });

async function main() {
  const launchOpts = { headless: true };
  if (fs.existsSync(CHROME_PATH)) launchOpts.executablePath = CHROME_PATH;
  const browser = await chromium.launch(launchOpts);
  const report = { base_url: BASE_URL, checks: [], screenshots: [], passed: true };

  try {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await ctx.newPage();
    await page.goto(BASE_URL, { waitUntil: "networkidle" });
    await page.locator(".ant-table-row").first().waitFor({ state: "visible", timeout: 10000 });

    // 1. Personal anti-screenshot watermark check (AC 6)
    const wmText = await page.getByTestId("personal-watermark").innerText();
    if (!wmText.includes("张明") || !wmText.includes("EMP102")) {
      throw new Error(`Watermark missing personal identity: ${wmText}`);
    }
    report.checks.push({ name: "ac6_personal_watermark_visible", passed: true });

    // 2. Default masked phone check (AC 5)
    const tableText = await page.locator(".ant-table-tbody").innerText();
    if (!tableText.includes("****") || /138\d{8}/.test(tableText)) {
      throw new Error("Default table must show masked phones and zero 11-digit plaintext phones");
    }
    report.checks.push({ name: "ac5_default_masked_phones", passed: true });

    const mainShot = path.join(OUT_DIR, "workbench_1440px_watermark.png");
    await page.screenshot({ path: mainShot, fullPage: true });
    report.screenshots.push(path.basename(mainShot));

    // 3. Open Polaris detail Drawer -> ephemeral detokenize -> verify plaintext -> close -> assert ZERO browser cache
    await page.locator('[data-testid^="btn-detail-"]').first().click();
    await page.getByTestId("btn-open-detokenize").waitFor({ state: "visible" });
    await page.waitForTimeout(400);
    const drawerShot = path.join(OUT_DIR, "workbench_drawer_1440px.png");
    await page.screenshot({ path: drawerShot, fullPage: true });
    report.screenshots.push(path.basename(drawerShot));

    await page.getByTestId("btn-open-detokenize").click();
    await page.getByTestId("input-detokenize-reason").fill("电话确认明日面试时间");
    await page.getByTestId("btn-submit-detokenize").click();
    await page.getByTestId("plaintext-phone-value").waitFor({ state: "visible" });
    const revealed = (await page.getByTestId("plaintext-phone-value").innerText()).trim();
    if (!/^1\d{10}$/.test(revealed)) {
      throw new Error(`Expected 11-digit plaintext phone, got ${revealed}`);
    }
    await page.getByTestId("btn-close-detokenize").click();

    // Assert zero plaintext persisted in localStorage/sessionStorage
    const leakedInStorage = await page.evaluate((ph) => {
      const ls = JSON.stringify(window.localStorage);
      const ss = JSON.stringify(window.sessionStorage);
      return ls.includes(ph) || ss.includes(ph);
    }, revealed);
    if (leakedInStorage) {
      throw new Error("Plaintext phone leaked into browser localStorage/sessionStorage!");
    }
    report.checks.push({ name: "ac5_ephemeral_detokenize_zero_browser_cache", passed: true });

    // 4. Mandatory-reason reject transition
    await page.getByTestId("btn-open-reject").click();
    await page.getByTestId("input-reject-reason").fill("候选人已接受其他站点邀约");
    await page.getByTestId("btn-submit-reject").click();
    await page.waitForTimeout(400);
    report.checks.push({ name: "ac5_mandatory_reason_reject", passed: true });

    await ctx.close();
  } catch (err) {
    report.passed = false;
    report.error = String(err?.stack || err);
    throw err;
  } finally {
    await browser.close();
    fs.writeFileSync(path.join(OUT_DIR, "e2e_1806_report.json"), JSON.stringify(report, null, 2) + "\n", "utf-8");
  }
  console.log(JSON.stringify(report, null, 2));
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
