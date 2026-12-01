/**
 * Centrahub: open Integrations (inspect dropdown) + SMS Settings fields; paste Evolution values if present.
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
const LOGIN_CO = "https://co.centrahubcrm.com/in/streamline/login.do";

const log = (...a) => console.log(...a);
async function shot(page, n) {
  fs.mkdirSync(OUT, { recursive: true });
  const p = path.join(OUT, `${n}.png`);
  await page.screenshot({ path: p, fullPage: false });
  log("SHOT", p);
}

async function gotoRetry(page, url, tries = 4) {
  let last;
  for (let i = 0; i < tries; i++) {
    try {
      await page.goto(url, { waitUntil: "domcontentloaded", timeout: 45000 });
      return;
    } catch (e) {
      last = e;
      log("GOTO_RETRY", i, url, e.message);
      await page.waitForTimeout(2000);
    }
  }
  throw last;
}

async function ensureLogin(page) {
  await gotoRetry(page, SETUP);
  await page.waitForTimeout(1500);
  if ((await page.locator('input[type="password"]').count()) === 0) {
    log("ALREADY_IN", page.url());
    return;
  }
  // try tenant login page first; fallback co login
  try {
    await page.locator('input[name*="user" i], input[type="text"]').first().fill(EMAIL, { timeout: 5000 });
    await page.locator('input[type="password"]').first().fill(PASSWORD);
    await page.locator('input[type="password"]').first().press("Enter");
    await page.waitForTimeout(4000);
  } catch {
    await gotoRetry(page, LOGIN_CO);
    await page.locator('input[name*="user" i], input[type="text"], input[type="email"]').first().fill(EMAIL);
    await page.locator('input[type="password"]').first().fill(PASSWORD);
    await page.locator('input[type="password"]').first().press("Enter");
    await page.waitForTimeout(4000);
  }
  log("AFTER_LOGIN", page.url());
  if (/otp|captcha|verification code/i.test(await page.innerText("body")) && /login/i.test(page.url())) {
    throw new Error("BLOCKED_OTP_OR_CAPTCHA");
  }
  await gotoRetry(page, SETUP);
  await page.waitForTimeout(2000);
}

async function clickMenu(page, text, cls) {
  const sel = cls
    ? page.locator(`a.${cls.split(" ").join(".")}`, { hasText: new RegExp(`^${text}$`, "i") })
    : page.locator("a", { hasText: new RegExp(`^\\s*${text}\\s*$`, "i") });
  const loc = sel.first();
  await loc.scrollIntoViewIfNeeded();
  await loc.click({ force: true });
  await page.waitForTimeout(3500);
  log("CLICKED", text, page.url());
}

async function dumpSelectsAndFields(page) {
  return page.evaluate(() => {
    const fields = Array.from(document.querySelectorAll("input, textarea, select")).map((el) => {
      const r = el.getBoundingClientRect();
      let label = "";
      if (el.id) {
        const lab = document.querySelector(`label[for="${el.id}"]`);
        if (lab) label = lab.innerText.trim().slice(0, 120);
      }
      const tr = el.closest("tr, .form-group, .row, li, td");
      if (!label && tr) label = (tr.innerText || "").trim().split("\n")[0].slice(0, 120);
      const opts =
        el.tagName === "SELECT"
          ? Array.from(el.options).map((o) => ({ v: o.value, t: o.text.slice(0, 80) })).slice(0, 40)
          : undefined;
      return {
        tag: el.tagName,
        type: el.type || "",
        id: el.id,
        name: el.name || "",
        placeholder: el.placeholder || "",
        label,
        value: (el.value || "").slice(0, 100),
        visible: r.width > 0 && r.height > 0 && el.type !== "hidden",
        x: Math.round(r.x),
        y: Math.round(r.y),
        opts,
      };
    });
    const links = Array.from(document.querySelectorAll("a, button"))
      .map((el) => ({
        text: (el.innerText || el.value || "").trim().slice(0, 80),
        href: el.getAttribute("href") || "",
      }))
      .filter((x) => x.text && /whatsapp|evolution|api|sms|save|test|webhook|integrat|gateway|channel/i.test(x.text))
      .slice(0, 60);
    return { fields, links, body: (document.body.innerText || "").slice(0, 6000) };
  });
}

async function fillFromFields(page, fields, apiKey) {
  const visible = fields.filter((f) => f.visible && f.tag !== "SELECT");
  const blob = (f) => `${f.label} ${f.name} ${f.id} ${f.placeholder}`.toLowerCase();
  const notes = [];
  const fill = async (pred, value, tag) => {
    const f = visible.find(pred);
    if (!f) {
      log("NO_MATCH", tag);
      return false;
    }
    const loc = f.id ? page.locator(`#${CSS.escape(f.id)}`) : page.locator(`[name="${f.name}"]`);
    await loc.first().fill(value, { force: true, timeout: 10000 });
    notes.push(`${tag}:${f.label || f.name || f.id}`);
    log("FILLED", tag, f.label || f.name || f.id);
    return true;
  };
  const a = await fill((f) => /base url|api url|server url|endpoint|host url|gateway|api endpoint/.test(blob(f)) || (/url/.test(blob(f)) && !/webhook/.test(blob(f))), BASE_URL, "URL");
  const b = await fill((f) => /instance|client id|clientid|account id|sender/.test(blob(f)), INSTANCE, "INSTANCE");
  const c = await fill((f) => /client secret|api key|apikey|token|secret|auth key|password/.test(blob(f)), apiKey, "KEY");
  return { a, b, c, notes };
}

async function main() {
  if (!PASSWORD) throw new Error("MISSING_PASSWORD");
  const apiKey = fs.readFileSync(KEY_FILE, "utf8").trim();
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch({ headless: false, channel: "chrome" }).catch(() => chromium.launch({ headless: false }));
  const context = await browser.newContext({ viewport: { width: 1440, height: 960 }, ignoreHTTPSErrors: true });
  const page = await context.newPage();
  const result = { ok: false, pages: [], notes: [], webhookUrl: null, testResult: null };

  try {
    await ensureLogin(page);
    await shot(page, "30_setup");

    // Integrations
    await clickMenu(page, "Integrations", "aParentFont aMenuColor");
    await shot(page, "31_integrations");
    let dump = await dumpSelectsAndFields(page);
    fs.writeFileSync(path.join(OUT, "31_integrations.json"), JSON.stringify(dump, null, 2));
    log("INTEGRATIONS_LINKS", JSON.stringify(dump.links));
    log("INTEGRATIONS_BODY", dump.body.slice(0, 2000));

    // Open any select on the right / choose WhatsApp-like option
    for (const f of dump.fields.filter((x) => x.tag === "SELECT" && x.visible)) {
      log("SELECT", f.id || f.name, f.opts);
      const wa = (f.opts || []).find((o) => /whatsapp|evolution|sms|api|gateway|message/i.test(o.t + o.v));
      if (wa) {
        const sel = f.id ? page.locator(`#${f.id}`) : page.locator(`[name="${f.name}"]`);
        await sel.selectOption(wa.v);
        result.notes.push(`selected ${wa.t}`);
        await page.waitForTimeout(2500);
        await shot(page, "32_select_" + (wa.t || "opt").replace(/\W+/g, "_").slice(0, 30));
      }
    }

    // Click WhatsApp-looking controls in content
    for (const t of ["WhatsApp", "Whatsapp", "Evolution", "API Settings", "Configure", "Add", "Edit"]) {
      const btn = page.getByText(t, { exact: false }).first();
      if ((await btn.count()) && (await btn.isVisible().catch(() => false))) {
        const box = await btn.boundingBox();
        if (box && box.x > 250) {
          await btn.click({ timeout: 3000 }).catch(() => {});
          await page.waitForTimeout(2000);
          result.notes.push("clicked content:" + t);
          await shot(page, "33_" + t.replace(/\s+/g, "_"));
        }
      }
    }

    dump = await dumpSelectsAndFields(page);
    fs.writeFileSync(path.join(OUT, "33_after_integrations_interact.json"), JSON.stringify(dump, null, 2));
    let fill = await fillFromFields(page, dump.fields, apiKey);
    result.notes.push(...fill.notes);

    // SMS Settings — common home for messaging gateways
    await clickMenu(page, "SMS Settings", "aChildFont aMenuColor");
    await shot(page, "40_sms");
    dump = await dumpSelectsAndFields(page);
    fs.writeFileSync(path.join(OUT, "40_sms.json"), JSON.stringify(dump, null, 2));
    log("SMS_LINKS", JSON.stringify(dump.links));
    log("SMS_BODY", dump.body.slice(0, 2500));
    log("SMS_FIELDS", JSON.stringify(dump.fields.filter((f) => f.visible), null, 2));

    for (const f of dump.fields.filter((x) => x.tag === "SELECT" && x.visible)) {
      log("SMS_SELECT", f.label, f.opts);
      const wa = (f.opts || []).find((o) => /whatsapp|evolution|custom|http|api|gateway/i.test(o.t + o.v));
      if (wa) {
        const sel = f.id ? page.locator(`#${f.id}`) : page.locator(`[name="${f.name}"]`);
        await sel.selectOption(wa.v).catch(async () => sel.selectOption({ label: wa.t }));
        await page.waitForTimeout(2500);
        result.notes.push("sms selected " + wa.t);
        await shot(page, "41_sms_provider");
      }
    }

    dump = await dumpSelectsAndFields(page);
    fs.writeFileSync(path.join(OUT, "41_sms_after_provider.json"), JSON.stringify(dump, null, 2));
    fill = await fillFromFields(page, dump.fields, apiKey);
    result.notes.push(...fill.notes);
    result.pages.push({ page: "SMS", fill });

    if (fill.a || fill.b || fill.c) {
      const save = page.locator('button:has-text("Save"), input[value="Save"], input[type="submit"][value*="Save" i]').first();
      if (await save.count()) {
        await save.click();
        await page.waitForTimeout(3000);
        result.notes.push("save clicked");
        await shot(page, "42_saved");
      }
      const test = page.locator('button:has-text("Test"), button:has-text("Send test"), input[value*="Test" i]').first();
      if (await test.count()) {
        await test.click();
        await page.waitForTimeout(1000);
        const phone = page.locator('input[type="tel"], input[name*="phone" i], input[placeholder*="phone" i]').first();
        if (await phone.count()) await phone.fill("97339999635");
        const send = page.locator('button:has-text("Send"), button:has-text("OK")').first();
        if (await send.count()) await send.click();
        result.testResult = "clicked";
        await page.waitForTimeout(2500);
        await shot(page, "43_test");
      } else result.testResult = "no_test_button";
      result.ok = Boolean(fill.a && fill.b && fill.c);
    }

    // App Registration
    await clickMenu(page, "App Registration", "aChildFont aMenuColor");
    await shot(page, "50_app_reg");
    dump = await dumpSelectsAndFields(page);
    fs.writeFileSync(path.join(OUT, "50_app_reg.json"), JSON.stringify(dump, null, 2));
    log("APP_BODY", dump.body.slice(0, 2000));
    log("APP_FIELDS", JSON.stringify(dump.fields.filter((f) => f.visible).slice(0, 40), null, 2));

    // webhook hunt across last body
    const m = dump.body.match(/https?:\/\/[^\s"'<>]+(?:webhook|whatsapp|incoming|callback)[^\s"'<>]*/i);
    if (m) result.webhookUrl = m[0].replace(/[.,;)\]]+$/, "");

    // Company Settings quick scan
    await clickMenu(page, "Company Settings", "aParentFont aMenuColor");
    await shot(page, "60_company");
    dump = await dumpSelectsAndFields(page);
    fs.writeFileSync(path.join(OUT, "60_company.json"), JSON.stringify(dump, null, 2));
    if (/whatsapp|evolution/i.test(dump.body)) result.notes.push("company page mentions whatsapp/evolution");

    result.url = page.url();
    fs.writeFileSync(path.join(OUT, "result3.json"), JSON.stringify(result, null, 2));
    log("RESULT", JSON.stringify(result));
    await page.waitForTimeout(4000);
  } catch (e) {
    result.error = String(e.message || e);
    fs.writeFileSync(path.join(OUT, "result3.json"), JSON.stringify(result, null, 2));
    await shot(page, "99_err3").catch(() => {});
    console.error(e);
    process.exitCode = 1;
  } finally {
    await browser.close().catch(() => {});
  }
}

main();
