/**
 * Centrahub: open Integrations → Third Party Apps / ERP Settings and paste Evolution values.
 */
import { chromium } from "playwright";
import fs from "fs";
import path from "path";
import os from "os";

const EMAIL = process.env.CENTRAHUB_EMAIL || "hassan@atlas-aluminum.com";
const PASSWORD = process.env.CENTRAHUB_PASSWORD || "";
const BASE_URL = "http://95.84.65.62:3300";
const INSTANCE = "CENTRAHUB";
const KEY_FILE = path.join(os.tmpdir(), "centrahub_instance_apikey.txt");
const OUT = path.join(os.tmpdir(), "crm_api_centrahub");
const SETUP =
  "https://atlasaluminum.crm.centrahubcrm.com/in/streamline/setup.do?isCloudAdvanceSettings=true";

const log = (...a) => console.log(...a);
async function shot(page, n) {
  const p = path.join(OUT, `${n}.png`);
  await page.screenshot({ path: p, fullPage: false });
  log("SHOT", p);
}
async function gotoRetry(page, url) {
  for (let i = 0; i < 4; i++) {
    try {
      await page.goto(url, { waitUntil: "domcontentloaded", timeout: 45000 });
      return;
    } catch (e) {
      log("retry", e.message);
      await page.waitForTimeout(2000);
    }
  }
  throw new Error("goto fail");
}

async function login(page) {
  await gotoRetry(page, SETUP);
  await page.waitForTimeout(1500);
  if ((await page.locator('input[type="password"]').count()) > 0) {
    await page.locator('input[name*="user" i], input[type="text"]').first().fill(EMAIL);
    await page.locator('input[type="password"]').first().fill(PASSWORD);
    await page.locator('input[type="password"]').first().press("Enter");
    await page.waitForTimeout(4000);
    await gotoRetry(page, SETUP);
    await page.waitForTimeout(2000);
  }
}

async function clickTextAnywhere(page, text) {
  // Prefer content-area (x>260) exact-ish match
  const clicked = await page.evaluate((t) => {
    const nodes = Array.from(document.querySelectorAll("a, span, div, li, td, button"));
    const exact = [];
    const partial = [];
    for (const el of nodes) {
      const txt = (el.innerText || "").trim();
      if (!txt) continue;
      const first = txt.split("\n")[0].trim();
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) continue;
      if (first === t) exact.push(el);
      else if (first.toLowerCase() === t.toLowerCase()) exact.push(el);
      else if (first.toLowerCase().includes(t.toLowerCase()) && first.length < 40) partial.push(el);
    }
    const pick = (exact[0] || partial[0]);
    if (!pick) return { ok: false };
    pick.scrollIntoView({ block: "center" });
    pick.click();
    return { ok: true, text: (pick.innerText || "").trim().slice(0, 60), x: pick.getBoundingClientRect().x };
  }, text);
  log("CLICK", text, clicked);
  await page.waitForTimeout(2800);
  return clicked.ok;
}

async function dump(page) {
  return page.evaluate(() => {
    const fields = Array.from(document.querySelectorAll("input, textarea, select")).map((el) => {
      const r = el.getBoundingClientRect();
      let label = "";
      if (el.id) {
        const lab = document.querySelector(`label[for="${el.id}"]`);
        if (lab) label = lab.innerText.trim().slice(0, 140);
      }
      const tr = el.closest("tr");
      if (!label && tr) {
        const td = tr.querySelector("td");
        if (td) label = (td.innerText || "").trim().split("\n")[0].slice(0, 140);
      }
      const opts =
        el.tagName === "SELECT"
          ? Array.from(el.options).slice(0, 60).map((o) => ({ v: o.value, t: o.text.trim().slice(0, 100) }))
          : undefined;
      return {
        tag: el.tagName,
        type: el.type || "",
        id: el.id,
        name: el.name || "",
        ph: el.placeholder || "",
        label,
        value: (el.value || "").slice(0, 100),
        vis: el.type !== "hidden" && r.width > 0 && r.height > 0,
        x: Math.round(r.x),
        y: Math.round(r.y),
        opts,
      };
    });
    const links = Array.from(document.querySelectorAll("a, button, span"))
      .map((el) => ({
        t: (el.innerText || "").trim().split("\n")[0].slice(0, 80),
        href: el.getAttribute?.("href") || "",
        x: Math.round(el.getBoundingClientRect().x),
      }))
      .filter((x) => x.t && x.t.length < 50)
      .filter((x) =>
        /third|party|whatsapp|evolution|twilio|api|setting|erp|telephony|sms|webhook|new |test|save|validate|enable/i.test(
          x.t
        )
      )
      .slice(0, 80);
    // right pane text
    let content = "";
    for (const el of document.querySelectorAll("div, td, form, section")) {
      const r = el.getBoundingClientRect();
      if (r.x < 280 || r.width < 350 || r.height < 150) continue;
      const t = (el.innerText || "").trim();
      if (t.length > content.length && t.length < 10000) content = t;
    }
    return { fields: fields.filter((f) => f.vis), links, content: content.slice(0, 6000) };
  });
}

async function fillEvolution(page, fields, apiKey) {
  const blob = (f) => `${f.label} ${f.name} ${f.id} ${f.ph}`.toLowerCase();
  const notes = [];
  const doFill = async (pred, val, tag) => {
    const f = fields.find((x) => x.vis && x.x > 250 && pred(x));
    if (!f) {
      log("NO", tag);
      return false;
    }
    const loc = f.id ? page.locator(`#${f.id}`) : page.locator(`[name="${f.name}"]`).first();
    await loc.fill(val, { force: true });
    notes.push(`${tag}<=${JSON.stringify(f.label || f.name || f.id)}`);
    log("FILLED", tag, f.label || f.name || f.id);
    return true;
  };
  // Prefer precise labels
  let a = await doFill((f) => /base url|api url|server url|application url|service url/.test(blob(f)), BASE_URL, "URL");
  if (!a) a = await doFill((f) => /(^| )url($| )/.test(blob(f)) && !/callback|js module|redirect/.test(blob(f)), BASE_URL, "URL");
  let b = await doFill((f) => /instance|client id|clientid|account id|username|user name/.test(blob(f)), INSTANCE, "INSTANCE");
  let c = await doFill((f) => /client secret|api key|apikey|access token|token|secret|auth key/.test(blob(f)), apiKey, "KEY");
  return { a, b, c, notes };
}

async function explore(page, label) {
  const d = await dump(page);
  fs.writeFileSync(path.join(OUT, `${label}.json`), JSON.stringify(d, null, 2));
  log(`---${label} CONTENT---\n`, d.content.slice(0, 2200));
  log(`${label}_LINKS`, JSON.stringify(d.links));
  log(`${label}_FIELDS`, JSON.stringify(d.fields, null, 2));
  return d;
}

async function main() {
  const apiKey = fs.readFileSync(KEY_FILE, "utf8").trim();
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch({ headless: false, channel: "chrome" }).catch(() => chromium.launch({ headless: false }));
  const context = await browser.newContext({ viewport: { width: 1440, height: 960 }, ignoreHTTPSErrors: true });
  const page = await context.newPage();
  const result = { ok: false, path: [], notes: [], fieldLabels: [], testResult: null, webhookUrl: null };

  try {
    await login(page);
    await shot(page, "100_setup");

    // Sidebar search Integration
    const search = page.locator("#searchMenu");
    await search.fill("Integration");
    await page.waitForTimeout(1500);
    await shot(page, "101_search_integration");
    await explore(page, "101_search");

    // Click Third Party Apps (under Security per menu dump)
    for (const t of ["Third Party Apps", "Third-Party App", "Third Party App", "Settings", "ERP"]) {
      const ok = await clickTextAnywhere(page, t);
      if (ok) {
        result.path.push(t);
        await shot(page, "102_" + t.replace(/\W+/g, "_"));
        await explore(page, "102_" + t.replace(/\W+/g, "_"));
      }
    }

    // Direct: Security → Third Party Apps via menu class
    await gotoRetry(page, SETUP);
    await page.waitForTimeout(1500);
    // Expand/search
    await page.locator("#searchMenu").fill("Third");
    await page.waitForTimeout(1200);
    await clickTextAnywhere(page, "Third Party Apps");
    await shot(page, "110_third_party");
    let d = await explore(page, "110_third_party");

    // Click apps that look like WhatsApp/Twilio/telephony/other
    for (const link of d.links) {
      if (/whatsapp|evolution|twilio|telephony|other|message|sms|api/i.test(link.t)) {
        await clickTextAnywhere(page, link.t);
        result.path.push(link.t);
        await shot(page, "111_" + link.t.replace(/\W+/g, "_").slice(0, 30));
        d = await explore(page, "111_" + link.t.replace(/\W+/g, "_").slice(0, 30));
      }
    }

    // Also open Integrations → ERP → Settings
    await gotoRetry(page, SETUP);
    await page.waitForTimeout(1000);
    await clickTextAnywhere(page, "Integrations");
    await clickTextAnywhere(page, "ERP");
    await clickTextAnywhere(page, "Settings");
    await shot(page, "120_erp_settings");
    d = await explore(page, "120_erp_settings");
    if (/new settings|new setting/i.test(d.content + JSON.stringify(d.links))) {
      await clickTextAnywhere(page, "New Settings");
      await shot(page, "121_new_erp");
      d = await explore(page, "121_new_erp");
    }

    // Try fill on current page
    let filled = await fillEvolution(page, d.fields, apiKey);
    result.notes.push(...filled.notes);
    result.fieldLabels = d.fields.map((f) => f.label || f.name || f.id);

    // If Third Party Apps page has tiles, click each visible tile in content
    await gotoRetry(page, SETUP);
    await page.locator("#searchMenu").fill("Third Party");
    await page.waitForTimeout(1000);
    await clickTextAnywhere(page, "Third Party Apps");
    await page.waitForTimeout(2000);
    // click every content link
    const tiles = await page.evaluate(() => {
      return Array.from(document.querySelectorAll("a, button, img, div"))
        .filter((el) => {
          const r = el.getBoundingClientRect();
          return r.x > 300 && r.y > 120 && r.width > 40 && r.height > 20;
        })
        .map((el) => (el.innerText || el.alt || el.title || "").trim().split("\n")[0])
        .filter((t) => t && t.length < 40)
        .filter((t, i, arr) => arr.indexOf(t) === i)
        .slice(0, 30);
    });
    log("TILES", tiles);
    for (const t of tiles) {
      if (!/whatsapp|twilio|telephony|sms|message|chat|api|other|custom|http/i.test(t)) continue;
      await clickTextAnywhere(page, t);
      await shot(page, "130_" + t.replace(/\W+/g, "_").slice(0, 24));
      d = await explore(page, "130_" + t.replace(/\W+/g, "_").slice(0, 24));
      filled = await fillEvolution(page, d.fields, apiKey);
      result.notes.push(...filled.notes);
      if (filled.a && filled.b && filled.c) {
        result.ok = true;
        const save = page.locator('button:has-text("Save"), input[value="Save"], a:has-text("Save")').first();
        if (await save.count()) {
          await save.click();
          result.notes.push("saved");
          await page.waitForTimeout(2500);
        }
        const test = page.locator('button:has-text("Test"), a:has-text("Test"), input[value*="Test" i]').first();
        if (await test.count()) {
          await test.click();
          result.testResult = "clicked";
          await page.waitForTimeout(2000);
        }
        await shot(page, "140_filled_saved");
        break;
      }
    }

    // webhook
    const body = await page.innerText("body");
    const m = body.match(/https?:\/\/[^\s"'<>]+(?:webhook|whatsapp|incoming|callback)[^\s"'<>]*/i);
    if (m) result.webhookUrl = m[0];

    fs.writeFileSync(path.join(OUT, "result5.json"), JSON.stringify(result, null, 2));
    log("RESULT", JSON.stringify(result));
    await page.waitForTimeout(5000);
  } catch (e) {
    result.error = String(e.message || e);
    fs.writeFileSync(path.join(OUT, "result5.json"), JSON.stringify(result, null, 2));
    await shot(page, "99_err5").catch(() => {});
    console.error(e);
    process.exitCode = 1;
  } finally {
    await browser.close().catch(() => {});
  }
}

main();
