/**
 * Inspect Centrahub Setup menu onclick handlers and open Integrations properly.
 */
import { chromium } from "playwright";
import fs from "fs";
import path from "path";
import os from "os";

const SETUP_URL =
  "https://atlasaluminum.crm.centrahubcrm.com/in/streamline/setup.do?isCloudAdvanceSettings=true";
const EMAIL = process.env.CENTRAHUB_EMAIL || "hassan@atlas-aluminum.com";
const PASSWORD = process.env.CENTRAHUB_PASSWORD || "";
const OUT_DIR = path.join(os.tmpdir(), "crm_api_centrahub");
const BASE_URL = "http://95.84.65.62:3300";
const INSTANCE = "CENTRAHUB";
const KEY_FILE = path.join(os.tmpdir(), "centrahub_instance_apikey.txt");

const log = (m) => console.log(m);
async function shot(page, name) {
  fs.mkdirSync(OUT_DIR, { recursive: true });
  const p = path.join(OUT_DIR, `${name}.png`);
  await page.screenshot({ path: p, fullPage: false });
  log("SHOT=" + p);
}

async function login(page) {
  await page.goto(SETUP_URL, { waitUntil: "domcontentloaded", timeout: 60000 });
  await page.waitForTimeout(1500);
  if ((await page.locator('input[type="password"]').count()) > 0) {
    await page.locator('input[name*="user" i], input[type="text"]').first().fill(EMAIL);
    await page.locator('input[type="password"]').first().fill(PASSWORD);
    await Promise.all([
      page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 30000 }).catch(() => {}),
      page.locator('input[type="password"]').first().press("Enter"),
    ]);
    await page.waitForTimeout(2000);
    await page.goto(SETUP_URL, { waitUntil: "domcontentloaded", timeout: 60000 });
    await page.waitForTimeout(2000);
  }
  log("URL=" + page.url());
}

async function main() {
  const apiKey = fs.readFileSync(KEY_FILE, "utf8").trim();
  fs.mkdirSync(OUT_DIR, { recursive: true });
  const browser = await chromium.launch({ headless: false, channel: "chrome" }).catch(() =>
    chromium.launch({ headless: false })
  );
  const context = await browser.newContext({
    viewport: { width: 1440, height: 960 },
    ignoreHTTPSErrors: true,
  });
  const page = await context.newPage();
  page.on("console", (msg) => {
    if (/error|integrat|whatsapp|setup/i.test(msg.text())) log("CONSOLE=" + msg.text());
  });

  try {
    await login(page);
    await shot(page, "20_setup");

    // Dump menu anchors with onclick / data attrs
    const menus = await page.evaluate(() => {
      return Array.from(document.querySelectorAll("a.aParentFont, a.aChildFont, a[onclick], a.aMenuColor"))
        .map((a) => ({
          text: (a.innerText || "").trim().split("\n")[0].slice(0, 80),
          href: a.getAttribute("href") || "",
          onclick: (a.getAttribute("onclick") || "").slice(0, 300),
          id: a.id,
          cls: a.className,
          parentOnclick: (a.parentElement?.getAttribute("onclick") || "").slice(0, 200),
        }))
        .filter((x) =>
          /integrat|sms|whatsapp|company|security|outlook|app reg|messenger|channel|communication/i.test(
            x.text + x.onclick
          )
        );
    });
    log("MENUS=" + JSON.stringify(menus, null, 2));
    fs.writeFileSync(path.join(OUT_DIR, "menus.json"), JSON.stringify(menus, null, 2));

    // Also dump global functions related to setup
    const globals = await page.evaluate(() => {
      const names = Object.getOwnPropertyNames(window).filter((n) =>
        /setup|menu|integrat|whatsapp|loadModule|openSetup|showSetup|fn_/i.test(n)
      );
      return names.slice(0, 80);
    });
    log("GLOBALS=" + JSON.stringify(globals));

    // Try clicking Integrations via DOM click with scroll
    const clickInfo = await page.evaluate(() => {
      const a = Array.from(document.querySelectorAll("a")).find(
        (el) => (el.innerText || "").trim() === "Integrations"
      );
      if (!a) return { ok: false, reason: "not found" };
      a.scrollIntoView({ block: "center" });
      const before = document.body.innerText.slice(0, 200);
      a.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window }));
      return {
        ok: true,
        onclick: a.getAttribute("onclick"),
        href: a.getAttribute("href"),
        html: a.outerHTML.slice(0, 500),
        before,
      };
    });
    log("CLICK_INFO=" + JSON.stringify(clickInfo, null, 2));
    await page.waitForTimeout(3000);
    await shot(page, "21_after_integrations_jsclick");

    let content = await page.evaluate(() => {
      const c =
        document.querySelector("#divSetupContent, #setupContent, #contentArea, #rightContent, .setup-content") ||
        document.querySelector("#content") ||
        document.body;
      return {
        title: document.title,
        text: (c.innerText || "").slice(0, 4000),
        html: (c.innerHTML || "").slice(0, 2000),
      };
    });
    log("CONTENT_TEXT=\n" + content.text.slice(0, 2500));
    fs.writeFileSync(path.join(OUT_DIR, "integrations_content.txt"), content.text);
    fs.writeFileSync(path.join(OUT_DIR, "integrations_content.html"), content.html);

    // If still personal info, try invoking common handlers from onclick strings
    for (const m of menus) {
      if (!/Integrations/i.test(m.text)) continue;
      if (m.onclick) {
        log("EVAL_ONCLICK=" + m.onclick);
        try {
          await page.evaluate((code) => {
            // eslint-disable-next-line no-eval
            eval(code);
          }, m.onclick);
          await page.waitForTimeout(2500);
          await shot(page, "22_eval_onclick");
        } catch (e) {
          log("ONCLICK_ERR=" + e.message);
        }
      }
    }

    // Probe network: listen for XHR after click
    const responses = [];
    page.on("response", async (res) => {
      const u = res.url();
      if (/setup|integrat|whatsapp|sms|api|config/i.test(u)) {
        responses.push({ url: u, status: res.status() });
      }
    });

    // Force Playwright click with force after scroll
    const integ = page.locator("a.aParentFont.aMenuColor", { hasText: /^Integrations$/ }).first();
    await integ.scrollIntoViewIfNeeded();
    await integ.click({ force: true });
    await page.waitForTimeout(4000);
    await shot(page, "23_force_click");
    log("RESPONSES=" + JSON.stringify(responses.slice(0, 30)));

    content = await page.evaluate(() => (document.body.innerText || "").slice(0, 5000));
    log("BODY_AFTER_FORCE=\n" + content.slice(0, 3000));
    fs.writeFileSync(path.join(OUT_DIR, "body_after_force.txt"), content);

    // Look for iframes
    const frames = page.frames().map((f) => f.url());
    log("FRAMES=" + JSON.stringify(frames));

    // Try SMS Settings similarly — often hosts WhatsApp gateway config
    const sms = page.locator("a.aChildFont.aMenuColor", { hasText: /^SMS Settings$/ }).first();
    if ((await sms.count()) > 0) {
      await sms.scrollIntoViewIfNeeded();
      await sms.click({ force: true });
      await page.waitForTimeout(4000);
      await shot(page, "24_sms");
      const smsText = await page.evaluate(() => (document.body.innerText || "").slice(0, 5000));
      fs.writeFileSync(path.join(OUT_DIR, "sms_body.txt"), smsText);
      log("SMS_BODY=\n" + smsText.slice(0, 2500));

      // Collect fields in SMS page
      const fields = await page.evaluate(() => {
        return Array.from(document.querySelectorAll("input:not([type=hidden]), textarea, select")).map((el) => {
          let label = "";
          if (el.id) {
            const lab = document.querySelector(`label[for="${el.id}"]`);
            if (lab) label = lab.innerText.trim();
          }
          const row = el.closest("tr");
          if (!label && row) label = (row.innerText || "").trim().split("\n")[0].slice(0, 100);
          return {
            type: el.type || el.tagName,
            id: el.id,
            name: el.name,
            placeholder: el.placeholder || "",
            label,
            value: (el.value || "").slice(0, 80),
          };
        });
      });
      log("SMS_FIELDS=" + JSON.stringify(fields, null, 2));
      fs.writeFileSync(path.join(OUT_DIR, "sms_fields.json"), JSON.stringify(fields, null, 2));

      // Fill if matching
      const fillOne = async (pred, value, tag) => {
        const f = fields.find(pred);
        if (!f) {
          log("NO_" + tag);
          return false;
        }
        const loc = f.id ? page.locator(`#${f.id}`) : page.locator(`[name="${f.name}"]`);
        await loc.first().fill(value, { force: true });
        log(`FILLED_${tag}=${f.label || f.name || f.id}`);
        return true;
      };
      const blob = (f) => `${f.label} ${f.name} ${f.id} ${f.placeholder}`.toLowerCase();
      await fillOne((f) => /url|endpoint|host|server|api/.test(blob(f)), BASE_URL, "URL");
      await fillOne((f) => /instance|client.?id|account/.test(blob(f)), INSTANCE, "INSTANCE");
      await fillOne((f) => /secret|api.?key|token|password|auth/.test(blob(f)), apiKey, "KEY");
      await shot(page, "25_sms_filled");
    }

    // Company Settings probe
    const company = page.locator("a.aParentFont.aMenuColor", { hasText: /^Company Settings$/ }).first();
    if ((await company.count()) > 0) {
      await company.scrollIntoViewIfNeeded();
      await company.click({ force: true });
      await page.waitForTimeout(3500);
      await shot(page, "26_company");
      const ct = await page.evaluate(() => (document.body.innerText || "").slice(0, 4000));
      fs.writeFileSync(path.join(OUT_DIR, "company_body.txt"), ct);
      log("COMPANY_SNIP=\n" + ct.slice(0, 2000));
    }

    // Dump all script src and any evolution mentions in page HTML
    const htmlHints = await page.evaluate(() => {
      const html = document.documentElement.innerHTML;
      const hits = [];
      for (const re of [/evolution/gi, /whatsapp/gi, /95\.84\.65\.62/g, /webhook/gi, /clientSecret/gi]) {
        const m = html.match(re);
        if (m) hits.push({ re: String(re), count: m.length });
      }
      return hits;
    });
    log("HTML_HINTS=" + JSON.stringify(htmlHints));

    fs.writeFileSync(
      path.join(OUT_DIR, "inspect_result.json"),
      JSON.stringify({ menus, globals, frames, responses: responses.slice(0, 50), htmlHints }, null, 2)
    );
    await page.waitForTimeout(3000);
  } catch (e) {
    console.error(e);
    await shot(page, "99_inspect_err");
    process.exitCode = 1;
  } finally {
    await browser.close().catch(() => {});
  }
}

main();
