// Playwright Screenshot Capture for KAN-81, KAN-77, KAN-82 against kanban-local-import
import fs from "node:fs";
import path from "node:path";
import { chromium } from "/home/adamoutler/kanban/kanban/web/node_modules/@playwright/test/index.mjs";

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1"]);
const RAW_BASE_URL = process.env.BASE_URL || "http://127.0.0.1:18970";
const RAW_SESSION_COOKIE = process.env.SESSION_COOKIE || "";

function validateConfig(rawBaseUrl, rawSessionCookie) {
  let parsedUrl;
  try {
    parsedUrl = new URL(rawBaseUrl);
  } catch {
    throw new Error(`Invalid BASE_URL: ${rawBaseUrl}`);
  }
  if (parsedUrl.protocol !== "https:" && parsedUrl.protocol !== "http:") {
    throw new Error(`Unsupported BASE_URL scheme: ${parsedUrl.protocol}`);
  }
  if (parsedUrl.username || parsedUrl.password) {
    throw new Error("BASE_URL must not contain embedded credentials");
  }
  const normalizedHost = parsedUrl.hostname.replace(/^\[|\]$/g, "").toLowerCase();
  if (!normalizedHost) {
    throw new Error("BASE_URL must include a hostname");
  }
  if (parsedUrl.protocol === "http:" && !LOOPBACK_HOSTS.has(normalizedHost)) {
    throw new Error(
      `Refusing to inject session cookie over plaintext HTTP host '${normalizedHost}'. ` +
        "Use HTTPS or a loopback host (127.0.0.1, localhost, [::1]).",
    );
  }
  const sessionCookie = rawSessionCookie.trim();
  if (!sessionCookie) {
    throw new Error(
      "SESSION_COOKIE environment variable is required and must be non-empty.",
    );
  }
  if (/[\x00-\x20\x7f]/.test(sessionCookie)) {
    throw new Error("SESSION_COOKIE contains invalid control or whitespace characters.");
  }
  return {
    baseUrl: parsedUrl.origin,
    cookieDomain: normalizedHost,
    cookieSecure: parsedUrl.protocol === "https:",
    sessionCookie,
  };
}

let CONFIG;
try {
  CONFIG = validateConfig(RAW_BASE_URL, RAW_SESSION_COOKIE);
} catch (err) {
  console.error(`Configuration error: ${err.message}`);
  process.exit(1);
}

const BASE_URL = CONFIG.baseUrl;

const VIEWPORTS = [
  { name: "1440x900-desktop-light", width: 1440, height: 900, theme: "light" },
  { name: "1440x900-desktop-dark", width: 1440, height: 900, theme: "dark" },
  { name: "768x1024-tablet", width: 768, height: 1024, theme: "light" },
  { name: "390x844-mobile-portrait", width: 390, height: 844, theme: "light" },
  { name: "844x390-mobile-landscape", width: 844, height: 390, theme: "light" },
];

const TARGETS = [
  {
    ticket: "KAN-81",
    url: `${BASE_URL}/projects/KAN/issues?layout=board&peek=KAN-81`,
    outDir: "/home/adamoutler/kanban/docs/qa/KAN-81/screenshots",
    action: async (page) => {
      await page.waitForTimeout(1500);
      await page.evaluate(() => {
        const el = document.querySelector(".kb-pdf-card") ||
                   document.querySelector('[aria-label^="PDF Attachment:"]') ||
                   document.querySelector('[data-testid="pdf-attachment-card"]') ||
                   document.querySelector('.split-section-attachments');
        if (el) {
          el.scrollIntoView({ behavior: "instant", block: "center" });
        }
      });
      await page.waitForTimeout(500);
    },
  },
  {
    ticket: "KAN-77",
    url: `${BASE_URL}/admin/imports`,
    outDir: "/home/adamoutler/kanban/docs/qa/KAN-77/screenshots",
    action: async (page) => {
      await page.waitForTimeout(1500);
      await page.evaluate(() => {
        const main = document.querySelector("main.kb-main-canvas");
        if (main) {
          main.scrollTop = 0;
        }
        window.scrollTo(0, 0);
      });
      await page.waitForTimeout(500);
    },
    extra: async (page) => {
      await page.evaluate(() => {
        const panel = document.querySelector('[data-testid="portable-export-panel"]');
        if (panel) {
          panel.scrollIntoView({ behavior: "instant", block: "center" });
        }
      });
      await page.waitForTimeout(500);
      const outPath = path.join("/home/adamoutler/kanban/docs/qa/KAN-77/screenshots", "1440x900-portable-export-card.png");
      await page.screenshot({ path: outPath, fullPage: false });
      console.log(`  -> Saved ${outPath}`);
    },
  },
  {
    ticket: "KAN-82",
    url: `${BASE_URL}/projects/KAN/issues?layout=board&peek=KANBA-1`,
    outDir: "/home/adamoutler/kanban/docs/qa/KAN-82/screenshots",
    action: async (page) => {
      await page.waitForTimeout(1500);
    },
  },
];

async function run() {
  // Keep Chromium's sandbox enabled by default. Only opt into --no-sandbox
  // inside unprivileged Linux containers targeting local loopback QA fixtures
  // by explicitly setting ALLOW_CHROME_NO_SANDBOX=1.
  const launchArgs = ["--disable-gpu", "--disable-dev-shm-usage"];
  if (process.env.ALLOW_CHROME_NO_SANDBOX === "1") {
    if (!LOOPBACK_HOSTS.has(CONFIG.cookieDomain)) {
      throw new Error(
        "ALLOW_CHROME_NO_SANDBOX=1 is restricted to loopback BASE_URL targets.",
      );
    }
    launchArgs.push("--no-sandbox");
  }
  console.log(`Starting Playwright screenshot capture against ${BASE_URL}...`);
  const browser = await chromium.launch({
    executablePath: "/usr/bin/google-chrome",
    headless: true,
    args: launchArgs,
  });

  for (const target of TARGETS) {
    fs.mkdirSync(target.outDir, { recursive: true });
    console.log(`\n=== Capturing screenshots for ${target.ticket} ===`);

    for (const vp of VIEWPORTS) {
      const context = await browser.newContext({
        viewport: { width: vp.width, height: vp.height },
        deviceScaleFactor: 1,
      });

      // Inject session cookie scoped to the validated BASE_URL origin
      await context.addCookies([
        {
          name: "kb_session",
          value: CONFIG.sessionCookie,
          domain: CONFIG.cookieDomain,
          path: "/",
          httpOnly: true,
          secure: CONFIG.cookieSecure,
          sameSite: "Lax",
        },
      ]);

      const page = await context.newPage();

      try {
        await page.goto(target.url, { waitUntil: "networkidle", timeout: 15000 });
      } catch (err) {
        console.warn(`Warning loading ${target.url}:`, err.message);
      }

      await page.waitForTimeout(1000);

      if (vp.theme === "dark") {
        await page.evaluate(() => {
          document.documentElement.setAttribute("data-theme", "dark");
          document.documentElement.dataset.theme = "dark";
          localStorage.setItem("theme", "dark");
        });
        await page.waitForTimeout(300);
      } else {
        await page.evaluate(() => {
          document.documentElement.setAttribute("data-theme", "light");
          document.documentElement.dataset.theme = "light";
          localStorage.setItem("theme", "light");
        });
        await page.waitForTimeout(200);
      }

      if (target.action) {
        try {
          await target.action(page);
        } catch (e) {
          console.warn(`Action failed for ${target.ticket}:`, e.message);
        }
      }

      const outPath = path.join(target.outDir, `${vp.name}.png`);
      await page.screenshot({ path: outPath, fullPage: false });
      console.log(`  -> Saved ${outPath}`);

      if (target.extra && vp.name === "1440x900-desktop-light") {
        try {
          await target.extra(page);
        } catch (e) {
          console.warn(`Extra screenshot failed for ${target.ticket}:`, e.message);
        }
      }

      await context.close();
    }
  }

  await browser.close();
  console.log("\nAll screenshots successfully captured!");
}

run().catch((err) => {
  console.error("Screenshot capture failed:", err);
  process.exit(1);
});
