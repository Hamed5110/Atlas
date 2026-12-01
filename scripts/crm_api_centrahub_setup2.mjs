/**
 * CRM_API — navigate Centrahub Setup → Integrations / WhatsApp and paste Evolution values.
 */
import { chromium } from "playwright";
import fs from "fs";
import path from "path";
import os from "os";

const SETUP_URL =
  "https://atlasaluminum.crm.centrahubcrm.com/in/streamline/setup.do?isCloudAdvanceSettings=true";
const EMAIL = process.env.CENTRAHUB_EMAIL || "hassan@atlas-aluminum.com";
const PASSWORD = process.env.CENTRAHUB_PASSWORD || "";
const BASE_URL = "http://95.84.65.62:3300";
const INSTANCE = "CENTRAHUB";
const KEY_FILE = path.join(os.tmpdir(), "centrahub_instance_apikey.txt");
const OUT_DIR = path.join(os.tmpdir(), "crm_api_centrahub");
const STATE = path.join(OUT_DIR, "storage.json");

function mask(s) {
  if (!s || s.length < 8) return "(short)";
  return `${s.slice(0, 4)}…${s.slice(-4)}`;
}
const log = (m) => console.log(m);
async function shot(page, name) {
  fs.mkdirSync(OUT_DIR, { recursive: true });
  const p = path.join(OUT_DIR, `${name}.png`);
  await page.screenshot({ path: p, fullPage: true });
  log(`SHOT=${p}`);
  return p;
}

async function loginIfNeeded(page) {
  await page.goto(SETUP_URL, { waitUntil: "domcontentloaded", timeout: 60000 });
  await page.waitForTimeout(2000);
  if ((await page.locator('input[type="password"]').count()) === 0) {
    log("SESSION_OK " + page.url());
    return;
  }
  log("LOGIN_REQUIRED");
  const user = page.locator('input[name*="user" i], input[type="email"], input[type="text"]').first();
  await user.fill(EMAIL);
  await page.locator('input[type="password"]').first().fill(PASSWORD);
  await page.locator('button[type="submit"], input[type="submit"]').first().click().catch(async () => {
    await page.locator('input[type="password"]').first().press("Enter");
  });
  await page.waitForTimeout(4000);
  log("AFTER_LOGIN " + page.url());
  if (/login\.do/i.test(page.url())) {
    const t = await page.innerText("body");
    if (/otp|captcha|verification/i.test(t)) throw new Error("BLOCKED_OTP_OR_CAPTCHA");
  }
  await page.goto(SETUP_URL, { waitUntil: "domcontentloaded", timeout: 60000 });
  await page.waitForTimeout(2000);
}

async function listSidebarLinks(page) {
  return page.evaluate(() => {
    const anchors = Array.from(document.querySelectorAll("a, span, div, li"));
    const interesting = [];
    for (const el of anchors) {
      const t = (el.innerText || "").trim();
      if (!t || t.length > 60) continue;
      if (/whatsapp|evolution|integrat|sms|messenger|channel|api|webhook|conversation/i.test(t)) {
        interesting.push({
          tag: el.tagName,
          text: t.split("\n")[0].trim(),
          href: el.href || el.getAttribute("href") || "",
          id: el.id || "",
          cls: (el.className || "").toString().slice(0, 80),
        });
      }
    }
    // unique by text+href
    const seen = new Set();
    return interesting.filter((x) => {
      const k = x.text + "|" + x.href;
      if (seen.has(k)) return false;
      seen.add(k);
      return true;
    });
  });
}

async function clickExactSidebar(page, exactText) {
  // Prefer left nav anchors with exact text
  const loc = page.locator("#leftNav, #sidebar, .sidebar, .setupNav, nav, #divSetupMenu, body").locator(`a, span`).filter({ hasText: new RegExp(`^\\s*${exactText}\\s*$`, "i") });
  const n = await loc.count();
  log(`CLICK_CANDIDATES_${exactText}=${n}`);
  for (let i = 0; i < Math.min(n, 8); i++) {
    const el = loc.nth(i);
    const box = await el.boundingBox().catch(() => null);
    const txt = (await el.innerText().catch(() => "")).trim();
    log(`  candidate[${i}] txt=${JSON.stringify(txt)} box=${JSON.stringify(box)}`);
  }
  // Try getByRole link
  const link = page.getByRole("link", { name: exactText, exact: true });
  if ((await link.count()) > 0) {
    await link.first().click({ timeout: 5000 });
    await page.waitForTimeout(2000);
    log(`CLICKED_ROLE_LINK=${exactText} url=${page.url()}`);
    return true;
  }
  // Try text in left column only (x < 350)
  const clicked = await page.evaluate((text) => {
    const nodes = Array.from(document.querySelectorAll("a, span, td, li, div"));
    for (const el of nodes) {
      const t = (el.innerText || "").trim();
      if (t !== text && t.split("\n")[0].trim() !== text) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) continue;
      if (r.left > 420) continue; // sidebar-ish
      el.click();
      return { ok: true, tag: el.tagName, left: r.left, top: r.top, href: el.href || "" };
    }
    return { ok: false };
  }, exactText);
  log(`CLICK_EVAL_${exactText}=${JSON.stringify(clicked)}`);
  if (clicked.ok) {
    await page.waitForTimeout(2000);
    return true;
  }
  return false;
}

async function searchMenu(page, q) {
  const search = page.locator("#searchMenu, input[placeholder*='Search' i]").first();
  if ((await search.count()) === 0) {
    log("SEARCH_NOT_FOUND");
    return;
  }
  await search.fill("");
  await search.fill(q);
  await page.waitForTimeout(1500);
  await shot(page, `search_${q.replace(/\s+/g, "_")}`);
  const items = await page.evaluate(() => {
    return Array.from(document.querySelectorAll("a, li, div, span"))
      .map((el) => ({
        text: (el.innerText || "").trim().split("\n")[0].slice(0, 80),
        href: el.href || "",
      }))
      .filter((x) => x.text && /whatsapp|evolution|integrat|sms|api/i.test(x.text))
      .slice(0, 40);
  });
  log(`SEARCH_${q}_HITS=${JSON.stringify(items)}`);
  // click first visible matching result in dropdown/list
  for (const hit of items) {
    if (/whatsapp|evolution/i.test(hit.text)) {
      const ok = await clickExactSidebar(page, hit.text.split(/\s{2,}/)[0]);
      if (ok) return hit.text;
      try {
        await page.getByText(hit.text, { exact: false }).first().click({ timeout: 2000 });
        await page.waitForTimeout(2000);
        log(`CLICKED_SEARCH_HIT=${hit.text}`);
        return hit.text;
      } catch {
        /* continue */
      }
    }
  }
  return null;
}

async function collectVisibleFields(page) {
  return page.evaluate(() => {
    const out = [];
    for (const el of Array.from(document.querySelectorAll("input, textarea, select"))) {
      const style = window.getComputedStyle(el);
      const r = el.getBoundingClientRect();
      const visible = style.display !== "none" && style.visibility !== "hidden" && r.width > 0 && r.height > 0;
      if (!visible && el.type === "hidden") {
        // skip pure hidden unless name interesting
        if (!/api|url|secret|instance|token|key|client|webhook|whatsapp|evolution/i.test(`${el.name}${el.id}`)) continue;
      } else if (!visible) continue;
      let label = "";
      if (el.id) {
        const lab = document.querySelector(`label[for="${el.id}"]`);
        if (lab) label = lab.innerText.trim().slice(0, 120);
      }
      if (!label) {
        let p = el.parentElement;
        for (let i = 0; i < 4 && p; i++) {
          const t = (p.innerText || "").trim();
          if (t && t.length < 160) {
            label = t.split("\n")[0].slice(0, 120);
            break;
          }
          p = p.parentElement;
        }
      }
      out.push({
        type: el.type || el.tagName.toLowerCase(),
        id: el.id,
        name: el.name || "",
        placeholder: el.placeholder || "",
        label,
        value: (el.value || "").slice(0, 60),
      });
    }
    return out;
  });
}

async function fillMatches(page, fields, apiKey) {
  const notes = [];
  const tryFill = async (kinds, value, tag) => {
    const match = fields.find((f) => {
      const blob = `${f.label} ${f.name} ${f.id} ${f.placeholder}`.toLowerCase();
      return kinds.some((k) => blob.includes(k));
    });
    if (!match) {
      log(`NO_MATCH=${tag}`);
      return false;
    }
    let loc = match.id ? page.locator(`#${match.id}`) : page.locator(`[name="${match.name}"]`);
    await loc.first().fill(value);
    log(`FILLED=${tag} label=${JSON.stringify(match.label)} name=${match.name} id=${match.id}`);
    notes.push(`${tag}<=${match.label || match.name || match.id}`);
    return true;
  };

  const a = await tryFill(
    ["base url", "api url", "server url", "endpoint", "host", "evolution"],
    BASE_URL,
    "base_url"
  );
  const b =
    (await tryFill(["instance name", "instance", "client id", "clientid"], INSTANCE, "instance")) ||
    (await tryFill(["client"], INSTANCE, "instance"));
  const c = await tryFill(
    ["client secret", "api key", "apikey", "api_key", "token", "secret", "access key"],
    apiKey,
    "api_key"
  );
  return { ok: a && b && c, notes, a, b, c };
}

async function main() {
  if (!PASSWORD) throw new Error("MISSING_PASSWORD");
  const apiKey = fs.readFileSync(KEY_FILE, "utf8").trim();
  log(`KEY_MASK=${mask(apiKey)}`);
  fs.mkdirSync(OUT_DIR, { recursive: true });

  const browser = await chromium.launch({ headless: false, channel: "chrome" }).catch(() =>
    chromium.launch({ headless: false })
  );
  const context = await browser.newContext({
    viewport: { width: 1440, height: 960 },
    ignoreHTTPSErrors: true,
    storageState: fs.existsSync(STATE) ? STATE : undefined,
  });
  const page = await context.newPage();
  const result = { ok: false, stage: "start", url: "", links: [], fields: [], notes: [], webhookUrl: null, testResult: null };

  try {
    await loginIfNeeded(page);
    await shot(page, "10_setup");
    result.url = page.url();

    const links = await listSidebarLinks(page);
    result.links = links;
    log("LINKS=" + JSON.stringify(links, null, 2));

    // Prefer Integrations under Administration
    let navigated = await clickExactSidebar(page, "Integrations");
    await shot(page, "11_integrations");
    log("URL_INTEGRATIONS=" + page.url());

    // Dump main content text
    const mainText = await page.evaluate(() => {
      const main = document.querySelector("#content, #main, .content, #divContent, form") || document.body;
      return (main.innerText || "").slice(0, 6000);
    });
    log("---INTEGRATIONS_TEXT---\n" + mainText.slice(0, 3000));
    fs.writeFileSync(path.join(OUT_DIR, "integrations_text.txt"), mainText);

    // Search WhatsApp / Evolution
    for (const q of ["WhatsApp", "Whatsapp", "Evolution", "API"]) {
      const hit = await searchMenu(page, q);
      if (hit) {
        result.notes.push(`search hit ${q}: ${hit}`);
        await shot(page, `12_after_search_${q}`);
        break;
      }
    }

    // Also try SMS Settings and App Registration
    if (!(await collectVisibleFields(page)).some((f) => /api|url|secret|instance|token/i.test(`${f.label}${f.name}`))) {
      for (const name of ["SMS Settings", "App Registration", "Messenger", "Channel", "Company Settings"]) {
        log(`TRY_NAV=${name}`);
        await page.goto(SETUP_URL, { waitUntil: "domcontentloaded", timeout: 60000 });
        await page.waitForTimeout(1500);
        await clickExactSidebar(page, name);
        await shot(page, `13_${name.replace(/\s+/g, "_")}`);
        const t = await page.evaluate(() => (document.body.innerText || "").slice(0, 2500));
        log(`TEXT_${name}=\n` + t.slice(0, 1500));
        fs.writeFileSync(path.join(OUT_DIR, `${name.replace(/\s+/g, "_")}.txt`), t);
        if (/whatsapp|evolution|api url|client secret|instance/i.test(t)) {
          result.notes.push(`found keywords under ${name}`);
          break;
        }
      }
    }

    // Click any visible WhatsApp-looking link in content
    const wa = page.getByText(/whatsapp|evolution api|evolution/i).first();
    if ((await wa.count()) > 0) {
      await wa.click({ timeout: 3000 }).catch(() => {});
      await page.waitForTimeout(2000);
      await shot(page, "14_whatsapp_click");
    }

    const fields = await collectVisibleFields(page);
    result.fields = fields;
    log("FIELDS=" + JSON.stringify(fields, null, 2));

    const fill = await fillMatches(page, fields, apiKey);
    result.notes.push(...fill.notes);
    await shot(page, "15_filled");

    if (fill.ok) {
      const save = page.locator('button:has-text("Save"), input[value="Save"], button:has-text("Update")').first();
      if ((await save.count()) > 0) {
        await save.click();
        await page.waitForTimeout(2500);
        result.notes.push("saved");
        log("SAVED");
      }
      await shot(page, "16_saved");

      const testBtn = page.locator('button:has-text("Send test"), button:has-text("Test"), button:has-text("Send Test")').first();
      if ((await testBtn.count()) > 0) {
        await testBtn.click();
        await page.waitForTimeout(1000);
        const phone = page.locator('input[type="tel"], input[name*="phone" i]').first();
        if ((await phone.count()) > 0) await phone.fill("97339999635");
        const send = page.locator('button:has-text("Send"), button:has-text("OK")').first();
        if ((await send.count()) > 0) await send.click();
        result.testResult = "clicked";
        await page.waitForTimeout(2000);
      } else {
        result.testResult = "no_button";
      }
      await shot(page, "17_test");
    }

    // webhook hunt
    const body = await page.innerText("body");
    const m = body.match(/https?:\/\/[^\s"'<>]+(?:webhook|whatsapp|incoming|callback)[^\s"'<>]*/i);
    if (m) result.webhookUrl = m[0].replace(/[.,;)\]]+$/, "");

    result.ok = fill.ok;
    result.stage = "done";
    result.url = page.url();
    await context.storageState({ path: STATE });
    fs.writeFileSync(path.join(OUT_DIR, "result2.json"), JSON.stringify(result, null, 2));
    log("RESULT=" + JSON.stringify({ ok: result.ok, notes: result.notes, testResult: result.testResult, webhookUrl: result.webhookUrl, url: result.url, fieldCount: fields.length }));
    await page.waitForTimeout(5000);
  } catch (e) {
    result.stage = "error";
    result.notes.push(String(e.message || e));
    fs.writeFileSync(path.join(OUT_DIR, "result2.json"), JSON.stringify(result, null, 2));
    await shot(page, "99_error").catch(() => {});
    console.error(e);
    process.exitCode = 1;
  } finally {
    await browser.close().catch(() => {});
  }
}

main();
