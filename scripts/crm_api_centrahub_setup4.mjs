/**
 * Open New SMS Settings / New App Registration forms and map fields for Evolution paste.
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
  throw new Error("goto failed " + url);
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

async function clickMenu(page, text, child = false) {
  const cls = child ? "aChildFont.aMenuColor" : "aParentFont.aMenuColor";
  const loc = page.locator(`a.${cls}`, { hasText: new RegExp(`^${text}$`, "i") }).first();
  await loc.scrollIntoViewIfNeeded();
  await loc.click({ force: true });
  await page.waitForTimeout(3000);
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
        const tds = tr.querySelectorAll("td");
        if (tds[0]) label = (tds[0].innerText || "").trim().slice(0, 140);
      }
      const opts =
        el.tagName === "SELECT"
          ? Array.from(el.options).slice(0, 50).map((o) => ({ v: o.value, t: o.text.trim().slice(0, 100) }))
          : undefined;
      return {
        tag: el.tagName,
        type: el.type || "",
        id: el.id,
        name: el.name || "",
        ph: el.placeholder || "",
        label,
        value: (el.value || "").slice(0, 80),
        vis: el.type !== "hidden" && r.width > 0 && r.height > 0,
        opts,
      };
    });
    const buttons = Array.from(document.querySelectorAll("a, button, input[type=button], input[type=submit]"))
      .map((el) => (el.innerText || el.value || "").trim())
      .filter(Boolean)
      .filter((t) => t.length < 60)
      .slice(0, 80);
    // content pane text excluding left nav if possible
    const panes = Array.from(document.querySelectorAll("div, td, section")).filter((el) => {
      const r = el.getBoundingClientRect();
      return r.x > 280 && r.width > 400 && r.height > 200;
    });
    let content = "";
    for (const p of panes.slice(0, 8)) {
      const t = (p.innerText || "").trim();
      if (t.length > content.length && t.length < 8000) content = t;
    }
    return { fields: fields.filter((f) => f.vis || f.tag === "SELECT"), buttons: [...new Set(buttons)], content: content.slice(0, 5000) };
  });
}

async function fill(page, fields, apiKey) {
  const blob = (f) => `${f.label} ${f.name} ${f.id} ${f.ph}`.toLowerCase();
  const notes = [];
  const doFill = async (pred, val, tag) => {
    const f = fields.find((x) => x.vis && pred(x));
    if (!f) {
      log("NO", tag);
      return false;
    }
    const loc = f.id ? page.locator(`#${f.id}`) : page.locator(`[name="${f.name}"]`);
    await loc.first().fill(val, { force: true });
    notes.push(`${tag}=${f.label || f.name || f.id}`);
    log("FILLED", tag, f.label || f.name || f.id);
    return true;
  };
  const a = await doFill((f) => /url|endpoint|host|server|gateway/.test(blob(f)), BASE_URL, "URL");
  const b = await doFill((f) => /instance|client.?id|account|username|user name|sender/.test(blob(f)), INSTANCE, "INSTANCE");
  const c = await doFill((f) => /secret|api.?key|token|password|auth/.test(blob(f)), apiKey, "KEY");
  return { a, b, c, notes };
}

async function main() {
  const apiKey = fs.readFileSync(KEY_FILE, "utf8").trim();
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch({ headless: false, channel: "chrome" }).catch(() => chromium.launch({ headless: false }));
  const context = await browser.newContext({ viewport: { width: 1440, height: 960 }, ignoreHTTPSErrors: true });
  const page = await context.newPage();
  const result = { ok: false, notes: [], labels: [], testResult: null, webhookUrl: null };

  try {
    await login(page);

    // SMS → New SMS Settings
    await clickMenu(page, "SMS Settings", true);
    await shot(page, "70_sms_list");
    await page.getByText("New SMS Settings", { exact: false }).first().click();
    await page.waitForTimeout(3000);
    await shot(page, "71_new_sms");
    let d = await dump(page);
    fs.writeFileSync(path.join(OUT, "71_new_sms.json"), JSON.stringify(d, null, 2));
    log("NEW_SMS_CONTENT", d.content.slice(0, 2500));
    log("NEW_SMS_BUTTONS", JSON.stringify(d.buttons));
    log("NEW_SMS_FIELDS", JSON.stringify(d.fields, null, 2));

    // Provider select
    for (const f of d.fields.filter((x) => x.tag === "SELECT")) {
      log("SELECT", f.label, f.name, f.opts);
      const opt = (f.opts || []).find((o) => /whatsapp|evolution|http|api|custom|generic|rest|webhook/i.test(o.t + " " + o.v));
      if (opt) {
        const sel = f.id ? page.locator(`#${f.id}`) : page.locator(`[name="${f.name}"]`);
        await sel.selectOption(opt.v).catch(async () => sel.selectOption({ label: opt.t }));
        result.notes.push("provider:" + opt.t);
        await page.waitForTimeout(2500);
        await shot(page, "72_provider_" + opt.t.replace(/\W+/g, "_").slice(0, 24));
      }
    }
    d = await dump(page);
    fs.writeFileSync(path.join(OUT, "72_after_provider.json"), JSON.stringify(d, null, 2));
    log("AFTER_PROVIDER_FIELDS", JSON.stringify(d.fields, null, 2));
    let filled = await fill(page, d.fields, apiKey);
    result.notes.push(...filled.notes);
    result.labels = d.fields.map((f) => f.label || f.name || f.id);
    await shot(page, "73_sms_filled");

    if (filled.a && filled.b && filled.c) {
      const save = page.locator('button:has-text("Save"), input[value="Save"], a:has-text("Save")').first();
      if (await save.count()) {
        await save.click();
        await page.waitForTimeout(3000);
        result.notes.push("sms saved");
        await shot(page, "74_sms_saved");
      }
      result.ok = true;
    }

    // App Registration → New
    await clickMenu(page, "App Registration", true);
    await page.getByText("New App Registration", { exact: false }).first().click();
    await page.waitForTimeout(3000);
    await shot(page, "80_new_app");
    d = await dump(page);
    fs.writeFileSync(path.join(OUT, "80_new_app.json"), JSON.stringify(d, null, 2));
    log("NEW_APP_CONTENT", d.content.slice(0, 2500));
    log("NEW_APP_FIELDS", JSON.stringify(d.fields, null, 2));
    if (!result.ok) {
      filled = await fill(page, d.fields, apiKey);
      result.notes.push(...filled.notes.map((n) => "app:" + n));
      if (filled.a && filled.b && filled.c) {
        const save = page.locator('button:has-text("Save"), input[value="Save"]').first();
        if (await save.count()) {
          await save.click();
          await page.waitForTimeout(2500);
          result.notes.push("app saved");
        }
        result.ok = true;
        await shot(page, "81_app_filled");
      }
    }

    // Integrations accordion / empty pane — click grey bar caret if any
    await clickMenu(page, "Integrations", false);
    await shot(page, "90_integ");
    // click right-side chevron-ish controls in content
    await page.evaluate(() => {
      const nodes = Array.from(document.querySelectorAll("*"));
      for (const el of nodes) {
        const r = el.getBoundingClientRect();
        if (r.x > 1000 && r.y > 100 && r.y < 200 && r.width < 40 && r.height < 40) {
          el.click();
        }
      }
    });
    await page.waitForTimeout(1500);
    await shot(page, "91_integ_chevron");
    d = await dump(page);
    fs.writeFileSync(path.join(OUT, "91_integ.json"), JSON.stringify(d, null, 2));
    log("INTEG_CONTENT", d.content.slice(0, 2000));

    // webhook hunt
    const body = await page.innerText("body");
    const m = body.match(/https?:\/\/[^\s"'<>]+(?:webhook|whatsapp|incoming|callback)[^\s"'<>]*/i);
    if (m) result.webhookUrl = m[0];

    fs.writeFileSync(path.join(OUT, "result4.json"), JSON.stringify(result, null, 2));
    log("RESULT", JSON.stringify(result));
    await page.waitForTimeout(4000);
  } catch (e) {
    result.error = String(e.message || e);
    fs.writeFileSync(path.join(OUT, "result4.json"), JSON.stringify(result, null, 2));
    await shot(page, "99_err4").catch(() => {});
    console.error(e);
    process.exitCode = 1;
  } finally {
    await browser.close().catch(() => {});
  }
}

main();
