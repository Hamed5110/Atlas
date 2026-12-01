/**
 * CRM_API — Centrahub WhatsApp/Evolution paste helper (CENTRAHUB only).
 * Does not touch Airfare / atlas-smoke-test.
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
const ARTIFACT = path.join(OUT_DIR, "result.json");

function mask(s) {
  if (!s || s.length < 8) return "(short)";
  return `${s.slice(0, 4)}…${s.slice(-4)}`;
}

function log(msg) {
  console.log(msg);
}

async function shot(page, name) {
  fs.mkdirSync(OUT_DIR, { recursive: true });
  const p = path.join(OUT_DIR, `${name}.png`);
  await page.screenshot({ path: p, fullPage: true });
  return p;
}

async function dumpText(page) {
  return page.evaluate(() => document.body?.innerText?.slice(0, 8000) || "");
}

async function main() {
  if (!PASSWORD) {
    console.error("MISSING_PASSWORD: set CENTRAHUB_PASSWORD env");
    process.exit(2);
  }
  if (!fs.existsSync(KEY_FILE)) {
    console.error("MISSING_KEY_FILE");
    process.exit(2);
  }
  const apiKey = fs.readFileSync(KEY_FILE, "utf8").trim();
  log(`KEY_MASK=${mask(apiKey)} len=${apiKey.length}`);
  fs.mkdirSync(OUT_DIR, { recursive: true });

  const result = {
    ok: false,
    stage: "start",
    url: "",
    labels: [],
    webhookUrl: null,
    testResult: null,
    notes: [],
  };

  const browser = await chromium.launch({
    headless: false,
    channel: "chrome",
  }).catch(async () =>
    chromium.launch({ headless: false })
  );

  const context = await browser.newContext({
    viewport: { width: 1400, height: 900 },
    ignoreHTTPSErrors: true,
  });
  const page = await context.newPage();

  try {
    result.stage = "navigate";
    await page.goto(SETUP_URL, { waitUntil: "domcontentloaded", timeout: 60000 });
    await page.waitForTimeout(2500);
    result.url = page.url();
    await shot(page, "01_after_nav");
    log(`URL_AFTER_NAV=${result.url}`);

    // Login if needed
    const body = (await dumpText(page)).toLowerCase();
    const needsLogin =
      /login|sign in|password|email/i.test(body) ||
      /login\.do/i.test(page.url()) ||
      (await page.locator('input[type="password"]').count()) > 0;

    if (needsLogin && (await page.locator('input[type="password"]').count()) > 0) {
      result.stage = "login";
      log("LOGIN_FORM_DETECTED");
      const emailSel = [
        'input[type="email"]',
        'input[name*="email" i]',
        'input[name*="user" i]',
        'input[id*="email" i]',
        'input[id*="user" i]',
        'input[type="text"]',
      ];
      let filledEmail = false;
      for (const sel of emailSel) {
        const loc = page.locator(sel).first();
        if ((await loc.count()) > 0 && (await loc.isVisible().catch(() => false))) {
          await loc.fill(EMAIL);
          filledEmail = true;
          log(`EMAIL_FILLED via ${sel}`);
          break;
        }
      }
      const pass = page.locator('input[type="password"]').first();
      await pass.fill(PASSWORD);
      log("PASSWORD_FILLED");
      await shot(page, "02_login_filled");

      // captcha / otp check before submit
      const preText = await dumpText(page);
      if (/captcha|recaptcha|otp|verification code|two.?factor|2fa/i.test(preText)) {
        result.stage = "blocked_otp_or_captcha_pre";
        result.notes.push("OTP/captcha visible before submit — user action required");
        await shot(page, "02b_blocked");
        fs.writeFileSync(ARTIFACT, JSON.stringify(result, null, 2));
        log("BLOCKED_OTP_OR_CAPTCHA_PRE");
        await page.waitForTimeout(120000);
        return;
      }

      const submit = page
        .locator(
          'button[type="submit"], input[type="submit"], button:has-text("Sign in"), button:has-text("Login"), button:has-text("Log in"), a:has-text("Sign in")'
        )
        .first();
      if ((await submit.count()) > 0) {
        await submit.click();
      } else {
        await pass.press("Enter");
      }
      await page.waitForTimeout(4000);
      result.url = page.url();
      await shot(page, "03_after_login");
      log(`URL_AFTER_LOGIN=${result.url}`);

      const post = await dumpText(page);
      if (/captcha|recaptcha|otp|verification code|two.?factor|enter.*(code|otp)/i.test(post) &&
          /login\.do/i.test(page.url())) {
        result.stage = "blocked_otp_or_captcha";
        result.notes.push("OTP/captcha after login — user action required");
        fs.writeFileSync(ARTIFACT, JSON.stringify(result, null, 2));
        log("BLOCKED_OTP_OR_CAPTCHA");
        await page.waitForTimeout(180000);
        return;
      }
      if (!filledEmail) result.notes.push("email field heuristic may have missed");
    } else {
      log("ALREADY_AUTHENTICATED_OR_NO_PASSWORD");
    }

    // Ensure on setup / advanced settings
    result.stage = "find_whatsapp";
    if (!/setup\.do|AdvanceSettings|settings/i.test(page.url())) {
      await page.goto(SETUP_URL, { waitUntil: "domcontentloaded", timeout: 60000 });
      await page.waitForTimeout(2000);
    }
    result.url = page.url();
    await shot(page, "04_setup");

    // Search page text / links for WhatsApp / Evolution / Integration
    const text = await dumpText(page);
    log("---PAGE_TEXT_SNIPPET---");
    log(text.slice(0, 2500));

    const linkCandidates = [
      /whatsapp/i,
      /evolution/i,
      /integration/i,
      /messaging/i,
      /api\s*key/i,
      /channel/i,
      /conversation/i,
    ];

    // Click likely nav items
    const clickTexts = [
      "WhatsApp",
      "Whatsapp",
      "Evolution",
      "Integration",
      "Integrations",
      "API",
      "Messaging",
      "Channels",
      "Conversation",
      "Advanced Settings",
      "Cloud Advance",
    ];
    for (const t of clickTexts) {
      const loc = page.getByText(t, { exact: false }).first();
      if ((await loc.count()) > 0 && (await loc.isVisible().catch(() => false))) {
        try {
          await loc.click({ timeout: 2000 });
          await page.waitForTimeout(1200);
          log(`CLICKED_TEXT=${t}`);
        } catch {
          /* ignore */
        }
      }
    }
    await shot(page, "05_after_nav_clicks");

    // Collect input labels
    const fields = await page.evaluate(() => {
      const out = [];
      const inputs = Array.from(
        document.querySelectorAll("input, textarea, select")
      );
      for (const el of inputs) {
        const id = el.id || "";
        const name = el.getAttribute("name") || "";
        const placeholder = el.getAttribute("placeholder") || "";
        const type = el.getAttribute("type") || el.tagName.toLowerCase();
        let label = "";
        if (id) {
          const lab = document.querySelector(`label[for="${CSS.escape(id)}"]`);
          if (lab) label = lab.innerText.trim();
        }
        if (!label) {
          const parentLabel = el.closest("label");
          if (parentLabel) label = parentLabel.innerText.trim().slice(0, 120);
        }
        if (!label) {
          const prev = el.previousElementSibling;
          if (prev) label = (prev.innerText || "").trim().slice(0, 120);
        }
        out.push({
          tag: el.tagName,
          type,
          id,
          name,
          placeholder,
          label,
          value: (el.value || "").slice(0, 40),
        });
      }
      return out;
    });
    result.labels = fields;
    log(`FIELD_COUNT=${fields.length}`);
    for (const f of fields.slice(0, 80)) {
      log(
        `FIELD type=${f.type} label=${JSON.stringify(f.label)} name=${f.name} id=${f.id} ph=${f.placeholder} val=${f.value}`
      );
    }

    // Map and fill
    result.stage = "paste";
    const scoreField = (f, kinds) => {
      const blob = `${f.label} ${f.name} ${f.id} ${f.placeholder}`.toLowerCase();
      return kinds.some((k) => blob.includes(k));
    };

    const fillByMatch = async (kinds, value, fieldName) => {
      const match = fields.find(
        (f) =>
          (f.type === "text" ||
            f.type === "password" ||
            f.type === "url" ||
            f.type === "textarea" ||
            f.tag === "TEXTAREA" ||
            f.type === "") &&
          scoreField(f, kinds)
      );
      if (!match) {
        log(`NO_MATCH_FOR=${fieldName}`);
        return false;
      }
      const sel = match.id
        ? `#${CSS.escape ? match.id : match.id}`
        : match.name
          ? `[name="${match.name}"]`
          : null;
      // Use playwright locators more reliably
      let locator = null;
      if (match.id) locator = page.locator(`#${match.id}`);
      else if (match.name) locator = page.locator(`[name="${match.name}"]`);
      if (!locator || (await locator.count()) === 0) {
        log(`LOCATOR_FAIL=${fieldName}`);
        return false;
      }
      await locator.first().fill(value);
      log(`FILLED=${fieldName} via id=${match.id} name=${match.name} label=${match.label}`);
      result.notes.push(`filled ${fieldName} label="${match.label}" name=${match.name} id=${match.id}`);
      return true;
    };

    // Prefer explicit Evolution-ish fields
    const filledUrl =
      (await fillByMatch(
        ["base url", "api url", "server url", "endpoint", "host url", "evolution url", "api endpoint"],
        BASE_URL,
        "base_url"
      )) ||
      (await fillByMatch(["url"], BASE_URL, "base_url_fallback"));

    const filledInst =
      (await fillByMatch(
        ["instance", "client id", "clientid", "instance name", "instanceName"],
        INSTANCE,
        "instance"
      )) ||
      (await fillByMatch(["client"], INSTANCE, "instance_fallback"));

    const filledKey =
      (await fillByMatch(
        [
          "client secret",
          "api key",
          "apikey",
          "api_key",
          "token",
          "secret",
          "access key",
        ],
        apiKey,
        "api_key"
      ));

    await shot(page, "06_after_fill");

    // Save
    const saveBtn = page
      .locator(
        'button:has-text("Save"), input[value="Save"], button:has-text("Update"), button:has-text("Submit"), input[type="submit"]'
      )
      .first();
    if ((await saveBtn.count()) > 0 && (await saveBtn.isVisible().catch(() => false))) {
      await saveBtn.click();
      await page.waitForTimeout(2500);
      log("SAVE_CLICKED");
      result.notes.push("save clicked");
    } else {
      log("SAVE_BUTTON_NOT_FOUND");
      result.notes.push("save button not found");
    }
    await shot(page, "07_after_save");

    // Test send
    result.stage = "test";
    const testBtn = page
      .locator(
        'button:has-text("Send test"), button:has-text("Test"), button:has-text("Send Test"), a:has-text("Send test")'
      )
      .first();
    if ((await testBtn.count()) > 0 && (await testBtn.isVisible().catch(() => false))) {
      await testBtn.click();
      await page.waitForTimeout(1500);
      // phone field if prompted
      const phone = page.locator('input[type="tel"], input[name*="phone" i], input[placeholder*="phone" i]').first();
      if ((await phone.count()) > 0 && (await phone.isVisible().catch(() => false))) {
        await phone.fill("97339999635");
        log("TEST_PHONE_FILLED");
      }
      const confirm = page.locator('button:has-text("Send"), button:has-text("OK"), button:has-text("Confirm")').first();
      if ((await confirm.count()) > 0) {
        await confirm.click();
      }
      await page.waitForTimeout(3000);
      result.testResult = "clicked";
      result.notes.push("send test clicked");
      log("TEST_CLICKED");
    } else {
      result.testResult = "no_test_button";
      log("TEST_BUTTON_NOT_FOUND");
    }
    await shot(page, "08_after_test");

    // Webhook URL hunt
    result.stage = "webhook_hunt";
    const fullText = await dumpText(page);
    const webhookMatch = fullText.match(
      /https?:\/\/[^\s"'<>]+(?:webhook|whatsapp|incoming|callback)[^\s"'<>]*/i
    );
    if (webhookMatch) {
      result.webhookUrl = webhookMatch[0].replace(/[.,;)\]]+$/, "");
      log(`WEBHOOK_CANDIDATE=${result.webhookUrl}`);
    } else {
      // look in inputs
      const wh = fields.find((f) =>
        /webhook|callback|inbound/i.test(`${f.label} ${f.name} ${f.id} ${f.value}`)
      );
      if (wh?.value && /^https?:\/\//i.test(wh.value)) {
        result.webhookUrl = wh.value;
        log(`WEBHOOK_FROM_FIELD=${result.webhookUrl}`);
      } else {
        log("WEBHOOK_NOT_FOUND_ON_PAGE");
      }
    }

    // Also scan hrefs
    const hrefs = await page.evaluate(() =>
      Array.from(document.querySelectorAll("a[href], input, textarea"))
        .map((el) => el.href || el.value || "")
        .filter((v) => /webhook|callback/i.test(v) && /^https?:\/\//i.test(v))
    );
    if (!result.webhookUrl && hrefs[0]) {
      result.webhookUrl = hrefs[0];
      log(`WEBHOOK_FROM_HREF=${result.webhookUrl}`);
    }

    result.ok = Boolean(filledUrl && filledInst && filledKey);
    result.stage = "done";
    result.url = page.url();
    result.notes.push(`filledUrl=${filledUrl} filledInst=${filledInst} filledKey=${filledKey}`);
    fs.writeFileSync(ARTIFACT, JSON.stringify(result, null, 2));
    log(`RESULT_OK=${result.ok}`);
    log(`ARTIFACT=${ARTIFACT}`);

    // Keep browser open briefly for visibility
    await page.waitForTimeout(8000);
  } catch (e) {
    result.stage = "error";
    result.notes.push(String(e?.message || e));
    fs.writeFileSync(ARTIFACT, JSON.stringify(result, null, 2));
    try {
      await shot(page, "99_error");
    } catch {
      /* ignore */
    }
    console.error("ERROR", e);
    process.exitCode = 1;
  } finally {
    await browser.close().catch(() => {});
  }
}

main();
