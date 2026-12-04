// Shared broker browser (Hark fix, bug #2).
//
// ROOT CAUSE this removes: every node script called
// chromium.launchPersistentContext(state/pw-profile) -> a brand-new Chrome, a
// brand-new login (captcha) and therefore a new broker session. The broker is
// single-session, so each new login kicked the previous one (and the operator),
// and pw_lock/pw_reset killed Chrome before/after every run. Dozens of logins per
// market hour = "can't log in" / "kicked out of the broker page".
//
// What this module does (required as the first line of every pw/*.js that uses
// the bot profile):
//   * patches chromium.launchPersistentContext(<...pw-profile>) so it ATTACHES to
//     ONE long-lived Chrome (started with --remote-debugging-port, default 9333,
//     on the same pw-profile) instead of launching a new one;
//   * hands the script the already logged-in broker tab and turns
//     page.goto("https://online.meibours.ir/...") into a no-op while that tab is
//     authenticated (navigation after login kills the session - BROKER_KNOWLEDGE §1);
//   * ctx.close() only closes tabs the script opened and disconnects - the shared
//     Chrome and its session stay alive;
//   * ctx.addCookies() is ignored (restoring an OLD cookie jar over a live session
//     logs it out);
//   * serialises scripts on the single tab with a cross-process lock
//     (state/ui.lock) and gives the morning order flow priority
//     (state/ui_priority, written by morning_orders.py).
//
// Rollback switch: set WARROBOT_SHARED_BROWSER=0 -> original behaviour.
"use strict";
const fs = require("fs");
const path = require("path");
const { spawn } = require("child_process");

const BASE = path.join(__dirname, "..");
const STATE = path.join(BASE, "state");
const PROFILE = path.join(STATE, "pw-profile");
const UI_LOCK = path.join(STATE, "ui.lock");
const UI_PRIORITY = path.join(STATE, "ui_priority");
const EVENTS = path.join(STATE, "session_events.jsonl");
const BROKER_HOST = "online.meibours.ir";

function cdpEndpoint() {
  if (process.env.WARROBOT_CDP) return process.env.WARROBOT_CDP;
  try {
    const cfg = JSON.parse(fs.readFileSync(path.join(BASE, "config.json"), "utf8"));
    const a = (cfg.broker || {}).debugger_address;
    if (a) return a.startsWith("http") ? a : "http://" + a;
  } catch (e) {}
  return "http://127.0.0.1:9333";
}

function logEvent(kind, extra) {
  try {
    fs.appendFileSync(EVENTS, JSON.stringify({ at: new Date().toISOString(), kind,
      script: path.basename(process.argv[1] || ""), pid: process.pid, ...(extra || {}) }) + "\n");
  } catch (e) {}
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function pidAlive(pid) {
  if (!pid || pid <= 0) return false;
  try { process.kill(pid, 0); return true; } catch (e) { return e.code === "EPERM"; }
}

function readLock(p) {
  try {
    const [pid, ts, name] = fs.readFileSync(p, "utf8").split("|");
    return { pid: parseInt(pid, 10) || 0, ts: parseFloat(ts) || 0, name: name || "" };
  } catch (e) { return null; }
}

// ---- cross-process lock on the single broker tab ---------------------------
const LOCK_STALE_SEC = parseFloat(process.env.WARROBOT_UI_LOCK_STALE || "600");
async function acquireUiLock(waitSec) {
  const prio = process.env.WARROBOT_UI_PRIORITY === "1";
  const t0 = Date.now();
  while ((Date.now() - t0) / 1000 < waitSec) {
    // non-priority scripts step aside while the morning order flow owns the tab
    if (!prio) {
      const pr = readLock(UI_PRIORITY);
      if (pr && pidAlive(pr.pid) && (Date.now() / 1000 - pr.ts) < 1800) { await sleep(500); continue; }
    }
    try {
      const fd = fs.openSync(UI_LOCK, "wx");
      fs.writeSync(fd, `${process.pid}|${Date.now() / 1000}|${path.basename(process.argv[1] || "")}`);
      fs.closeSync(fd);
      return true;
    } catch (e) {
      const cur = readLock(UI_LOCK);
      if (cur && cur.pid === process.pid) return true;
      // Hark fix 2026-11-29: the owner creates the file ("wx") and writes "pid|ts|name" a moment later. A reader
      // in between saw an empty file -> pid 0 -> "stale" -> deleted a LIVE lock (ui_lock_stale_removed owner pid 0
      // at 09:11 on 2026-11-29) and two scripts drove the one broker tab together. Young empty file = held.
      if (cur && !cur.pid) {
        let young = false;
        try { young = (Date.now() - fs.statSync(UI_LOCK).mtimeMs) < 15000; } catch (e2) { young = false; }
        if (young) { await sleep(300); continue; }
      }
      const age = cur ? Date.now() / 1000 - cur.ts : 1e9;
      if (!cur || !pidAlive(cur.pid) || age > LOCK_STALE_SEC) {
        try { fs.unlinkSync(UI_LOCK); } catch (e2) {}
        logEvent("ui_lock_stale_removed", { owner: cur });
        continue;
      }
    }
    await sleep(300);
  }
  return false;
}
function releaseUiLock() {
  const cur = readLock(UI_LOCK);
  if (cur && cur.pid === process.pid) { try { fs.unlinkSync(UI_LOCK); } catch (e) {} }
}
process.on("exit", releaseUiLock);

// ---- shared Chrome ----------------------------------------------------------
function chromePath() {
  const cands = [
    process.env.WARROBOT_CHROME,
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
    path.join(process.env.LOCALAPPDATA || "", "Google", "Chrome", "Application", "chrome.exe"),
  ].filter(Boolean);
  return cands.find((p) => { try { return fs.existsSync(p); } catch (e) { return false; } });
}

async function cdpAlive(ep) {
  try {
    const r = await fetch(ep.replace(/\/$/, "") + "/json/version", { signal: AbortSignal.timeout(2500) });
    return r.ok;
  } catch (e) { return false; }
}

function chromeArgs(ep) {
  const port = (ep.match(/:(\d+)/) || [])[1] || "9333";
  return [
    `--remote-debugging-port=${port}`, "--remote-debugging-address=127.0.0.1",
    "--remote-allow-origins=*",
    `--user-data-dir=${PROFILE}`, "--no-first-run", "--no-default-browser-check",
    "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
    "--disable-backgrounding-occluded-windows",
    "https://online.meibours.ir/",
  ];
}

async function ensureChrome(ep) {
  if (await cdpAlive(ep)) return true;
  const exe = chromePath();
  if (!exe) return false;
  logEvent("shared_chrome_start", { ep });
  try {
    const ch = spawn(exe, chromeArgs(ep), { detached: true, stdio: "ignore", windowsHide: false });
    ch.unref();
  } catch (e) { return false; }
  for (let i = 0; i < 40; i++) { await sleep(500); if (await cdpAlive(ep)) return true; }
  return false;
}

function isBrokerUrl(u) { return String(u || "").includes(BROKER_HOST); }
function isLoginUrl(u) { return /login/i.test(String(u || "")); }

function pickMainPage(ctx) {
  const pages = ctx.pages();
  return pages.find((p) => isBrokerUrl(p.url()) && !isLoginUrl(p.url()))
      || pages.find((p) => isBrokerUrl(p.url()))
      || pages[0] || null;
}

// Hark fix 2026-11-28 (watchlist_tab_not_opened): scripts that drive the trading UI (golden-layout
// tabs «دیده بان», order ticket) need the trading page (/ = /Home/Default/page-1). pnl/data agents run
// advanced_portfolio_values.js, which CLICKS to /Home/RealtimePortfolioAdvanced and leaves the shared tab
// there; the guard below then turned flow.js's goto("/") into a no-op, so every order on 2026-11-28 failed.
// For the UI scripts listed here a goto to the broker root from a NON-trading page now really navigates
// home (a same-session page load, exactly what the portfolio click already does all day; the session
// survived dozens of them on 2026-11-28). Rollback switch: WARROBOT_HOME_RETURN=0.
const HOME_RETURN_SCRIPTS = (process.env.WARROBOT_HOME_RETURN_SCRIPTS ||
  "flow.js,run_order.js,order.js,order2.js,order3.js,cancel_menu.js,cancel_order.js,cancel_delete.js")
  .split(",").map((x) => x.trim().toLowerCase()).filter(Boolean);
function brokerPath(u) {
  try { return new URL(String(u)).pathname.replace(/\/+$/, "").toLowerCase(); } catch (e) { return null; }
}
function isBrokerRoot(u) { return isBrokerUrl(u) && brokerPath(u) === ""; }
function isTradingPage(u) {
  const p = brokerPath(u);
  return p === null || p === "" || p.startsWith("/home/default") || p.startsWith("/home/index");
}
function homeReturnWanted() {
  if (process.env.WARROBOT_HOME_RETURN === "0") return false;
  return HOME_RETURN_SCRIPTS.includes(path.basename(process.argv[1] || "").toLowerCase());
}

function wrapPage(page) {
  if (!page || page.__warrobotWrapped) return page;
  const origGoto = page.goto.bind(page);
  page.goto = async (url, opts) => {
    const cur = page.url();
    // never navigate an authenticated broker tab (that drops the session)
    if (isBrokerUrl(url) && isBrokerUrl(cur) && !isLoginUrl(cur)) {
      if (isBrokerRoot(url) && !isTradingPage(cur) && homeReturnWanted()) {
        logEvent("goto_home_from_subpage", { url, cur });
        // Hark fix 2026-11-29: page.goto("/") (no Referer) landed on /Login twice today (08:44, 09:05: session
        // dropped, morning lost) while the in-app link clicks of advanced_portfolio_values.js never did.
        // Go home the way a user does: click the site's own link to "/" (page 1); goto only as a fallback.
        let r = null, how = "link";
        const clicked = await page.evaluate(() => {
          const vis = (e) => { const b = e.getBoundingClientRect(); return b.width > 0 && b.height > 0; };
          const links = Array.from(document.querySelectorAll('a[href="/"]'));
          const a = links.find((x) => vis(x) && (x.textContent || "").trim() === "1") || links.find(vis) || links[0];
          if (!a) return false;
          ["mousedown", "mouseup", "click"].forEach((e) =>
            a.dispatchEvent(new MouseEvent(e, { bubbles: true, cancelable: true, view: window })));
          return true;
        }).catch(() => false);
        if (clicked) {
          try {
            await page.waitForURL((u) => isTradingPage(u.href) || isLoginUrl(u.href),
                                  { timeout: 30000, waitUntil: "domcontentloaded" });
          } catch (e) { how = "link_timeout"; }
        }
        if (!clicked || (!isTradingPage(page.url()) && !isLoginUrl(page.url()))) {
          how = clicked ? "goto_after_link" : "goto";
          r = await origGoto(url, { ...(opts || {}), referer: cur });
        }
        await page.waitForSelector("span.lm_title", { timeout: 20000 }).catch(() => {});
        logEvent("home_returned", { url: page.url(), how });
        return r;
      }
      logEvent("goto_skipped", { url, cur });
      return null;
    }
    return origGoto(url, opts);
  };
  page.__warrobotOrigGoto = origGoto;   // explicit bypass (keepalive.js re-login on a dead session)
  const origClose = page.close.bind(page);
  page.close = async () => { logEvent("main_page_close_ignored"); };
  page.__warrobotOrigClose = origClose;
  page.__warrobotWrapped = true;
  return page;
}

function install() {
  if (process.env.WARROBOT_SHARED_BROWSER === "0") return;
  let pw;
  try { pw = require("playwright"); } catch (e) { return; }
  const chromium = pw.chromium;
  if (!chromium || chromium.__warrobotShared) return;
  const origLaunch = chromium.launchPersistentContext.bind(chromium);

  chromium.launchPersistentContext = async (userDataDir, options) => {
    const isBot = path.resolve(String(userDataDir || "")).toLowerCase() === path.resolve(PROFILE).toLowerCase();
    if (!isBot) return origLaunch(userDataDir, options);
    const ep = cdpEndpoint();
    const waitSec = parseFloat(process.env.WARROBOT_UI_LOCK_WAIT || "300");
    const gotLock = await acquireUiLock(waitSec);
    if (!gotLock) logEvent("ui_lock_timeout", { waitSec });
    let browser = null;
    try {
      if (await ensureChrome(ep)) browser = await chromium.connectOverCDP(ep, { timeout: 20000 });
    } catch (e) { browser = null; logEvent("cdp_connect_failed", { err: String(e).slice(0, 160) }); }
    if (!browser) {
      // degraded mode: the old behaviour (separate Chrome) so nothing is worse than before
      logEvent("fallback_launch_persistent");
      const ctx0 = await origLaunch(userDataDir, options);
      const c0 = ctx0.close.bind(ctx0);
      ctx0.close = async () => { try { await c0(); } finally { releaseUiLock(); } };
      return ctx0;
    }
    const real = browser.contexts()[0] || await browser.newContext();
    let main = pickMainPage(real);
    if (!main) main = await real.newPage();
    wrapPage(main);
    const opened = [];
    let closed = false;
    const ctx = new Proxy(real, {
      get(target, prop) {
        if (prop === "pages") return () => [main, ...target.pages().filter((p) => p !== main)];
        if (prop === "newPage") return async () => { const p = await target.newPage(); opened.push(p); return p; };
        if (prop === "addCookies") return async () => { logEvent("addCookies_ignored_shared"); };
        if (prop === "close") return async () => {
          if (closed) return; closed = true;
          for (const p of opened) { try { await p.close(); } catch (e) {} }
          try { await browser.close(); } catch (e) {}   // CDP: disconnect only
          releaseUiLock();
        };
        if (prop === "__warrobotShared") return true;
        const v = target[prop];
        return typeof v === "function" ? v.bind(target) : v;
      },
    });
    logEvent("attached_shared", { url: main.url() });
    return ctx;
  };
  chromium.__warrobotShared = true;
}

install();
module.exports = { cdpEndpoint, ensureChrome, cdpAlive, acquireUiLock, releaseUiLock, chromeArgs, isLoginUrl };
