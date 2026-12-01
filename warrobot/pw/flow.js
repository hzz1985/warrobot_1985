require("./cdp_shared"); // shared logged-in broker browser (Hark fix #2)
/**
 * Order flow: bind a symbol, type quantity/price with read-back verification,
 * click buy/sell, then prove what the broker actually recorded.
 *
 *   node flow.js <symbol> <isin> <qty> <price> [scope] [side]
 *        side: "sell" for a sell ticket, otherwise buy
 *        FLOW_DRY=1 -> everything except the final click (rehearsal)
 *
 * Output JSON (stdout):
 *   bound, limit, qty, intended_price, price_ok, count_ok, dry,
 *   placed_price, placed_orderid, mismatch, mismatch_fixed,
 *   submitted, message, url
 */
const fs = require("fs"), path = require("path"), { execFileSync } = require("child_process");
const { chromium } = require("playwright");
const SESSION = require("./session");

const BASE = path.join(__dirname, "..");
const PROFILE = path.join(BASE, "state", "pw-profile");
const CREDS = JSON.parse(fs.readFileSync(path.join(BASE, "state", "credentials.json"), "utf8"));
const OCR = path.join(BASE, "ocr", "read2.js");
const PNG = path.join(BASE, "data", "captcha_pw.png");
const API = "https://api.meibours.ir/Web/V1";
const RUNS = path.join(BASE, "state", "flow_runs.jsonl");
// Hark fix 2026-11-29: every run's full result (calls, toasts, overlays, broker check) is kept for diagnosis;
// before this the callers kept only "message" and no_order_response could not be explained.
function emit(o) {
  const line = JSON.stringify(o);
  try {
    fs.appendFileSync(RUNS, JSON.stringify({ at: new Date().toISOString(), dry: process.env.FLOW_DRY === "1",
      symbol: process.argv[2] || "", isin: process.argv[3] || "", ...o }) + "\n");
  } catch (e) {}
  console.log(line);
}

function solve(uri) {
  if (!uri || !uri.startsWith("data:image")) return "";
  fs.writeFileSync(PNG, Buffer.from(uri.split(",")[1], "base64"));
  try {
    const out = execFileSync(process.execPath, [OCR, PNG], { encoding: "utf8", timeout: 180000 });
    return String(JSON.parse((out || "{}").trim() || "{}").text || "");
  } catch (e) { return ""; }
}

(async () => {
  const symbol = process.argv[2] || "";
  const isin = process.argv[3] || "";
  const wantQty = parseInt(process.argv[4] || "0", 10);
  const wantPrice = process.argv[5] ? parseFloat(process.argv[5]) : 0;
  const side = String(process.argv[7] || process.argv[6] || "buy").toLowerCase() === "sell"
    ? "sell" : "buy";

  const out = { url: "", bound: "", limit: 0, qty: 0, intended_price: wantPrice || null,
                price_ok: false, count_ok: false, placed_price: null,
                placed_orderid: null, mismatch: null, mismatch_fixed: null,
                submitted: false, message: "", side, calls: [] };

  const ctx = await chromium.launchPersistentContext(PROFILE, {
    channel: "chrome", headless: false,
    args: ["--no-first-run", "--no-default-browser-check"],
  });
  await SESSION.load(ctx);
  const page = ctx.pages()[0] || await ctx.newPage();

  page.on("response", async (r) => {
    const u = r.url();
    if (/Order\/(Post|Delete|SendMultipleOrders)|Customer\/SendOrder|Agreement/i.test(u)) {
      try {
        out.calls.push({ req: u.split("?")[0].split("/").slice(-2).join("/"),
                         status: r.status(), body: (await r.text()).slice(0, 800), at: Date.now() });
      } catch (e) {}
    }
  });

  function visibleEl(sel) {
    const all = Array.from(document.querySelectorAll(sel));
    return all.find((x) => {
      const r = x.getBoundingClientRect();
      const st = window.getComputedStyle(x);
      return r.width > 0 && r.height > 0 && st.visibility !== "hidden" && st.display !== "none";
    }) || all[0] || null;
  }
  async function setVal(sel, val) {
    return await page.evaluate(({ sel, val }) => {
      const visibleEl = (s) => {
        const all = Array.from(document.querySelectorAll(s));
        return all.find((x) => {
          const r = x.getBoundingClientRect();
          const st = window.getComputedStyle(x);
          return r.width > 0 && r.height > 0 && st.visibility !== "hidden" && st.display !== "none";
        }) || all[0] || null;
      };
      const el = visibleEl(sel);
      if (!el) return false;
      const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype
                                                      : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(proto, "value").set.call(el, String(val));
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    }, { sel, val });
  }
  async function readVal(sel) {
    return await page.evaluate((sel) => {
      const all = Array.from(document.querySelectorAll(sel));
      const el = all.find((x) => {
        const r = x.getBoundingClientRect();
        const st = window.getComputedStyle(x);
        return r.width > 0 && r.height > 0 && st.visibility !== "hidden" && st.display !== "none";
      }) || all[0];
      return el ? String(el.value || "") : "";
    }, sel);
  }
  async function loginFormVisible() {
    return await page.evaluate(() => {
      if (!/login/i.test(location.href)) return false;
      const u = document.querySelector("#username");
      if (!u) return false;
      const r = u.getBoundingClientRect();
      const st = window.getComputedStyle(u);
      return r.width > 0 && r.height > 0 && st.visibility !== "hidden" && st.display !== "none";
    });
  }

  await page.goto("https://online.meibours.ir/", { waitUntil: "domcontentloaded", timeout: 60000 });
  await page.waitForTimeout(3500);
  // Hark fix 2026-11-29: one failed OCR login made every later flow return login_blocked (90 s throttle)
  // -> morning 08:45 sent 0 of 6. Now: wait out the throttle (max 100 s), up to 3 login attempts.
  out.login_attempts = 0;
  for (let la = 0; la < 3 && (await SESSION.needLogin(page)); la++) {
    let _gate = SESSION.loginAllowed();
    const _t0 = Date.now();
    while (!_gate.ok && _gate.reason === "login_throttled" && Date.now() - _t0 < 100000) {
      await page.waitForTimeout(3000);
      _gate = SESSION.loginAllowed();
    }
    if (!(await SESSION.needLogin(page))) break;
    if (!_gate.ok) {
      emit({ message: "login_blocked", reason: _gate.reason, day: _gate.day, login_attempts: out.login_attempts });
      await ctx.close();
      return;
    }
    SESSION.noteLogin();
    out.login_attempts = la + 1;
    let code = "";
    for (let i = 0; i < 4; i++) {
      await page.click("#captcha-img", { force: true }).catch(() => {});
      await page.waitForTimeout(2000);
      code = solve(await page.getAttribute("#captcha-img", "src").catch(() => ""));
      if (code.length === 4) break;
    }
    await setVal("#username", CREDS.user);
    await setVal("#password", CREDS.password);
    await setVal("#captcha", code);
    await page.evaluate(() => {
      if (typeof submitForm === "function") submitForm();
      else document.getElementById("main-form")?.click();
    });
    await page.waitForTimeout(12000);
  }
  out.url = page.url();
  if (/login/i.test(out.url)) {
    out.message = "login_failed";
    emit(out);
    await SESSION.save(ctx).catch(()=>{});
 await ctx.close();
    return;
  }

  // ---- open the watchlist tab (normalized match), then bind ---------------
  const tabNorm = (t) => String(t || "")
    .replace(/[\u200c\u200f\u200e\u00a0]/g, "")
    .replace(/[ي]/g, "ی").replace(/[ك]/g, "ک")
    .replace(/\s+/g, " ").trim();

  async function openWatchTab() {
    const res = await page.evaluate(() => {
      const norm = (t) => String(t || "")
        .replace(/[\u200c\u200f\u200e\u00a0]/g, "")
        .replace(/[ي]/g, "ی").replace(/[ك]/g, "ک")
        .replace(/\s+/g, " ").trim();
      const titles = Array.from(document.querySelectorAll("span.lm_title"));
      const names = titles.map((x) => norm(x.innerText));
      const wanted = ["دیده بان", "دیده‌بان", "ديده بان"];
      const target = titles.find((x) => wanted.includes(norm(x.innerText))) ||
                     titles.find((x) => norm(x.innerText).includes("دیده"));
      if (!target) return { ok: false, names: names.slice(0, 8) };
      const t = target.closest("a,div,li") || target;
      ["mousedown", "mouseup", "click"].forEach((e) =>
        t.dispatchEvent(new MouseEvent(e, { bubbles: true, cancelable: true, view: window })));
      return { ok: true, title: norm(target.innerText) };
    });
    out.tab_open = res;
    await page.waitForTimeout(2500);
  }

  async function searchVisible() {
    return await page.evaluate(() => {
      const el = document.querySelector("#txt_search");
      if (!el) return false;
      const r = el.getBoundingClientRect();
      const st = window.getComputedStyle(el);
      return r.width > 0 && r.height > 0 && st.visibility !== "hidden" && st.display !== "none";
    });
  }

  for (let t = 0; t < 3 && !(await searchVisible()); t++) {
    await openWatchTab();
    await page.waitForTimeout(1200);
  }
  if (!(await searchVisible())) {
    out.message = "watchlist_tab_not_opened";
    emit(out);
    await ctx.close();
    return;
  }

  // ---- bind: type -> pick the suggestion whose base name matches ------------
  const norm = (t) => String(t || "")
    .replace(/[\u200c\u200f\u200e\u00a0]/g, "")
    .replace(/[ي]/g, "ی").replace(/[ك]/g, "ک")
    .replace(/\s+/g, " ").trim();

  // Hark fix 2026-11-28: the broker's symbol box (angucomplete) searches on KEYUP. Playwright's
  // keyboard.type() sends Persian letters as insertText (no keydown/keyup) -> no suggestion list ->
  // bind failed. Real key events via CDP Input.dispatchKeyEvent make the list appear.
  let _cdp = null;
  async function typeKeys(text) {
    try {
      if (!_cdp) _cdp = await page.context().newCDPSession(page);
      for (const ch of String(text)) {
        await _cdp.send("Input.dispatchKeyEvent", { type: "keyDown", key: ch, text: ch, unmodifiedText: ch });
        await _cdp.send("Input.dispatchKeyEvent", { type: "keyUp", key: ch });
        await page.waitForTimeout(90);
      }
      return true;
    } catch (e) {
      out.type_err = String(e).slice(0, 120);
      await page.keyboard.type(text, { delay: 90 });   // old path as a fallback
      return false;
    }
  }
  async function typeSymbol() {
    const box2 = page.locator("#txt_search:visible").first();
    await box2.scrollIntoViewIfNeeded().catch(() => {});
    await box2.click({ timeout: 15000 }).catch(() => {});
    await box2.fill("").catch(() => {});
    await typeKeys(symbol);
    await page.waitForTimeout(2200);
  }

  async function clickSuggestion() {
    // Hark fix 2026-11-28: each suggestion row carries isin="..." -> pick the row of OUR isin
    // (e.g. «فگستر» lists فگستر1 IRO3IZIZ0001, فگستر3 IRO3IZIZ0003, فگسترح1 IRR3IZIZ0101).
    if (isin) {
      const byIsin = await page.evaluate((isin) => {
        const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
        const rows = Array.from(document.querySelectorAll("[isin]")).filter(vis);
        const el = rows.find((r) => String(r.getAttribute("isin") || "").trim() === isin);
        if (!el) return { clicked: false, isin_rows: rows.map((r) => r.getAttribute("isin")).slice(0, 8) };
        ["mousedown", "mouseup", "click"].forEach((ev) =>
          el.dispatchEvent(new MouseEvent(ev, { bubbles: true, cancelable: true, view: window })));
        return { clicked: true, by: "isin", matched: String(el.getAttribute("symbol") || "").slice(0, 40) };
      }, isin);
      if (byIsin.clicked || (byIsin.isin_rows || []).length) return byIsin;   // rows shown but not ours -> do not guess
    }
    return await page.evaluate((sym) => {
      const norm = (t) => String(t || "")
    .replace(/[\u200c\u200f\u200e\u00a0]/g, "")
    .replace(/[ي]/g, "ی").replace(/[ك]/g, "ک")
    .replace(/\s+/g, " ").trim();
      const want = norm(sym);
      const vis = (e) => {
        const r = e.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      };
      const items = [];
      document.querySelectorAll("div,li,span").forEach((e) => {
        if (!vis(e)) return;
        if (e.closest("[id^=row_]")) return;
        const t = norm(e.innerText);
        if (!t || t.length > 60) return;
        if (!t.startsWith(want)) return;
        items.push({ e, t });
      });
      // prefer "نام - شرح" items, then the shortest exact prefix
      const pick = items.find((x) => x.t.includes(" - ")) || items[0];
      if (!pick) return { clicked: false, seen: [] };
      const node = pick.e.closest("li,div") || pick.e;
      ["mousedown", "mouseup", "click"].forEach((ev) =>
        node.dispatchEvent(new MouseEvent(ev, { bubbles: true, cancelable: true, view: window })));
      return { clicked: true, matched: pick.t.slice(0, 40) };
    }, symbol);
  }

  async function gridFallback() {
    return await page.evaluate((sym) => {
      const norm = (t) => String(t || "")
    .replace(/[\u200c\u200f\u200e\u00a0]/g, "")
    .replace(/[ي]/g, "ی").replace(/[ك]/g, "ک")
    .replace(/\s+/g, " ").trim();
      const want = norm(sym);
      const rows = Array.from(document.querySelectorAll("[id^=row_]")).filter((r) => {
        const b = r.getBoundingClientRect();
        return b.width > 0 && b.height > 0;
      });
      const el = rows.find((r) => norm(r.innerText).startsWith(want));
      if (!el) return { clicked: false, rows: rows.length };
      ["mousedown", "mouseup", "click"].forEach((e) =>
        el.dispatchEvent(new MouseEvent(e, { bubbles: true, cancelable: true, view: window })));
      return { clicked: true, row_id: el.id };
    }, symbol);
  }

  out.bind_attempts = [];
  for (let attempt = 0; attempt < 3; attempt++) {
    await typeSymbol();
    let info = await clickSuggestion();
    await page.waitForTimeout(2200);
    out.bound = await page.evaluate(() => {
      const all = Array.from(document.querySelectorAll("#fulltextContainer"));
      const el = all.find((x) => {
        const r = x.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      }) || all[0];
      return (el?.innerText || "").trim().slice(0, 40);
    });
    if (!out.bound || !norm(out.bound).includes(norm(symbol))) {
      info = { ...info, ...(await gridFallback()) };
      await page.waitForTimeout(2000);
      out.bound = await page.evaluate(() => {
        const all = Array.from(document.querySelectorAll("#fulltextContainer"));
        const el = all.find((x) => {
          const r = x.getBoundingClientRect();
          return r.width > 0 && r.height > 0;
        }) || all[0];
        return (el?.innerText || "").trim().slice(0, 40);
      });
    }
    out.bind_attempts.push(info);
    if (out.bound && norm(out.bound).includes(norm(symbol))) break;
    await page.waitForTimeout(800);
  }
  if (!out.bound || !norm(out.bound).includes(norm(symbol))) {
    out.message = "bind_mismatch wanted=" + symbol + " got=" + (out.bound || "");
    emit(out);
    await ctx.close();
    return;
  }

  // ---- quantity / price, typed and read back -----------------------------
  const bodyText = await page.evaluate(() => (document.body.innerText || "").replace(/\s+/g, " "));
  const lm = bodyText.match(/آستانه\s*حجم[^\d]{0,6}([\d,]+)\s*[-–]\s*([\d,]+)/);
  out.limit = lm ? parseInt(lm[2].replace(/,/g, ""), 10) : 0;
  const panelPrice = await page.evaluate(() =>
    parseFloat(document.querySelector("#send_order_txtPrice")?.value || "0") || 0);
  out.qty = out.limit ? Math.min(wantQty || out.limit, out.limit) : (wantQty || 0);
  const intended = wantPrice || panelPrice;
  out.intended_price = intended || null;

  for (let attempt = 0; attempt < 3; attempt++) {
    await setVal("#send_order_txtCount", out.qty);
    await setVal("#send_order_txtPrice", intended);
    await page.waitForTimeout(250);
    const c = (await readVal("#send_order_txtCount")).replace(/[,\s]/g, "");
    const p = (await readVal("#send_order_txtPrice")).replace(/[,\s]/g, "");
    out.count_ok = c === String(out.qty);
    out.price_ok = String(p) === String(intended);
    if (out.count_ok && out.price_ok) break;
  }
  if (!out.count_ok || !out.price_ok) {
    out.message = `field_mismatch intended=${intended} price_ok=${out.price_ok} count_ok=${out.count_ok}`;
    emit(out);
    await ctx.close();
    return;
  }

  // ==== Hark fix 2026-11-29 (no_order_response / submit 0 of N) =========================================
  // Evidence 2026-11-29: 22 of 23 live clicks never reached the broker (GetTodayOrders listed only توسن 09:11:50).
  //  * شغدیر carries a broker caution statement (ClientSideAlert type 4 «بیانیه اطلاع از ابهام معاملات تحت
  //    احتیاط»). Its click opened #modal-index (tick + «تایید» needed) and sent nothing; the modal stayed open and
  //    covered the send button, so every later click (getByRole link «خرید») timed out (8 s), the old code
  //    clicked the modal's «تایید» without the tick (no effect) and timed out again: 30 s per order, no request.
  //    توسن 09:11 worked only because that run reloaded the page (modal gone).
  //  * old fallback clicked <a id=send_order_btnBuySell>; the handler sits on the inner div #send_order_btnSendOrder.
  //  * sells never selected the sell tab (.orderside86), so «فروش» was never clickable (no sell ever succeeded).
  // New rules: select the side tab, close leftover dialogs (decline only, never accept), verify the button is on
  // top, click it ONCE, handle the caution statement (decline + report unless the user enabled
  // config broker.accept_caution_statement), read the API answer + toasts, prove the order in
  // GetTodayOrders/GetOpenOrder by isin + side (new orderid only). A live order for the same isin + side today
  // = already placed -> never sent again (no duplicates on retries).
  const API_TODAY = API + "/Order/GetTodayOrders/Customer/GetCustomerTodayOrders";
  const API_OPEN = API + "/Order/GetOpenOrder/OpenOrder";
  const sideId = side === "sell" ? 86 : 65;
  const sideFa = side === "sell" ? "فروش" : "خرید";

  async function brokerOrders() {
    return await page.evaluate(async ({ a, b }) => {
      const get = async (u) => {
        try { const r = await fetch(u, { credentials: "include" }); const t = await r.text();
              const d = JSON.parse(t); return { ok: r.status === 200 && d.IsSuccessfull !== false, data: d.Data || [], status: r.status }; }
        catch (e) { return { ok: false, data: [], err: String(e).slice(0, 80) }; }
      };
      return { today: await get(a), open: await get(b) };
    }, { a: API_TODAY, b: API_OPEN }).catch((e) => ({ today: { ok: false, data: [] }, open: { ok: false, data: [] }, err: String(e).slice(0, 80) }));
  }
  const isLiveOrder = (o) => !o.errorcode &&
    !/(حذف|لغو|خطا|رد شد|منقضی)/.test(String(o.status || "")) &&
    !/(delet|cancel|error|reject|expir)/i.test(String(o.state || ""));
  const mineOrders = (snap) => {
    const all = [...(snap.today.data || []), ...(snap.open.data || [])];
    const seen = new Set(), res = [];
    for (const o of all) {
      const id = String(o.orderid || "");
      if (!id || seen.has(id)) continue;
      const sameIsin = isin ? String(o.nsccode || "").trim() === isin
                            : norm(String(o.symbol || "")).replace(/\d+$/, "") === norm(symbol);
      const sameSide = Number(o.ordersideid) === sideId || String(o.orderside || "").includes(sideFa);
      if (sameIsin && sameSide) { seen.add(id); res.push(o); }
    }
    return res;
  };

  async function sendBtnState() {
    return await page.evaluate((want) => {
      const vis = (e) => { if (!e) return false; const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
        return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none"; };
      const btn = Array.from(document.querySelectorAll("#send_order_btnSendOrder")).find(vis) ||
                  document.querySelector("#send_order_btnSendOrder");
      if (!btn) return { exists: false };
      btn.scrollIntoView({ block: "center", inline: "center" });
      const r = btn.getBoundingClientRect();
      const x = r.left + r.width / 2, y = r.top + r.height / 2;
      const top = document.elementFromPoint(x, y);
      const onTop = !!top && (top === btn || btn.contains(top));
      let cover = null;
      if (!onTop && top) {
        let n = top, root = top;
        while (n && n !== document.body) {
          const st = getComputedStyle(n);
          if ((st.position === "fixed" || st.position === "absolute") && (parseInt(st.zIndex || "0", 10) > 0 || st.position === "fixed")) root = n;
          n = n.parentElement;
        }
        cover = { tag: root.tagName, id: root.id, cls: String(root.className || "").slice(0, 80),
                  text: (root.innerText || "").replace(/\s+/g, " ").trim().slice(0, 240) };
      }
      const text = (btn.innerText || btn.textContent || "").trim();
      return { exists: true, visible: vis(btn), text, sideOk: text === want, onTop, cover, tag: btn.tagName };
    }, buttonName).catch((e) => ({ exists: false, err: String(e).slice(0, 80) }));
  }

  // close covering dialogs. NEVER accepts a legal agreement (توافق نامه / تحت احتیاط) or changes a password.
  async function clearOverlays() {
    const res = await page.evaluate(() => {
      const vis = (e) => { if (!e) return false; const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
        return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none" && s.opacity !== "0"; };
      const t = (e) => (e.innerText || e.textContent || e.value || "").replace(/\s+/g, " ").trim();
      const fire = (el) => ["mousedown", "mouseup", "click"].forEach((ev) =>
        el.dispatchEvent(new MouseEvent(ev, { bubbles: true, cancelable: true, view: window })));
      const done = [];
      // 1) broker-wide online agreement (توافق نامه): needs the user - neither accept nor reject it
      const agr = document.getElementById("agreement-text-body");
      if (agr && vis(agr)) return { done, blocked: "online_agreement_modal_needs_user" };
      // 1b) per-symbol caution statement (#modal-index / #message_alert, «بیانیه اطلاع از ابهام معاملات تحت احتیاط»)
      //     left open by an earlier order: decline it with its own «انصراف» (closeModal) or ×. Never «تایید».
      const mi = document.getElementById("modal-index");
      if (mi && vis(mi)) {
        const cancel = Array.from(mi.querySelectorAll(".btn-cancel, button.close")).find(vis);
        const title = ((document.getElementById("modal-title") || {}).innerText || "").trim().slice(0, 60);
        if (cancel) { fire(cancel); done.push("modal_index_cancelled:" + title); }
        else { mi.style.display = "none"; done.push("modal_index_hidden:" + title); }
      }
      // 2) the order confirm modal left open by an earlier run: close it, never confirm here
      const cm = document.getElementById("sendorder_confirmModal");
      if (cm && vis(cm)) { cm.style.display = "none"; done.push("stale_confirm_hidden"); }
      // 3) any other visible dialog / overlay: its close-type button
      const CLOSE = /^(×|✕|x|بستن|انصراف|بعدا|بعداً|متوجه شدم|فعلا نه|فعلاً نه|خیر|close|ok|باشه|تایید|تأیید)$/i;
      const NEVER = /(قبول|پذیرش|می‌پذیرم|میپذیرم|موافقم|تغییر|ارسال|خرید|فروش)/;
      const roots = Array.from(document.querySelectorAll(
        ".modal, [role=dialog], .bootbox, .swal2-container, .jconfirm, .ui-dialog, .k-window, #siteVersionContainer, .introjs-overlay, .introjs-tooltip, [class*=guided], [class*=tour], [class*=popup], [class*=Popup], [id*=modal], [id*=Modal]"))
        .filter(vis).filter((e) => !e.closest("#sendorder-container") && !e.closest("#modal-index"))
        .filter((e) => { const st = getComputedStyle(e), b = e.getBoundingClientRect();   // real overlays only
                         return (st.position === "fixed" || st.position === "absolute") && b.width > 200 && b.height > 80; });
      for (const r of roots) {
        const txt = t(r);
        if (/توافق ?نامه|تحت احتیاط|تحت احتياط/.test(txt) && !/پیغام|پیام/.test(txt)) { done.push("agreement_like_left:" + txt.slice(0, 60)); continue; }
        const cands = Array.from(r.querySelectorAll("button, a, input[type=button], .close, [data-dismiss], span, div")).filter(vis)
          .filter((e) => e.children.length <= 2);
        // a dialog about orders (حذف/لغو/سفارش): only a pure close/cancel, never «تایید»
        const strict = /(حذف|لغو|ابطال|سفارش)/.test(txt);
        const SAFE = /^(×|✕|x|بستن|انصراف|close)$/i;
        const btn = cands.find((e) => e.matches(".close, [data-dismiss], [aria-label=Close], [aria-label=close]")) ||
                    cands.find((e) => (strict ? SAFE : CLOSE).test(t(e)) && !NEVER.test(t(e)));
        if (btn) { fire(btn); done.push("closed:" + (t(btn) || btn.className).slice(0, 20) + "@" + txt.slice(0, 50)); }
      }
      return { done };
    }).catch((e) => ({ done: [], err: String(e).slice(0, 80) }));
    await page.keyboard.press("Escape").catch(() => {});
    await page.waitForTimeout(600);
    return res;
  }

  async function installNotifyHook() {
    await page.evaluate(() => {
      if (window.__harkNotifyHook) return;
      window.__harkNotes = [];
      const push = (kind, a) => { try { window.__harkNotes.push({ t: Date.now(), kind,
        type: a && a.type, text: String((a && (a.text || a.message)) || a || "").replace(/<[^>]+>/g, " ").slice(0, 300) }); } catch (e) {} };
      if (typeof window.Notify === "function") {
        const o = window.Notify;
        window.Notify = function (m) { push("notify", m); return o.apply(this, arguments); };
      }
      try {
        if (window.layoutApi && typeof window.layoutApi.showModalAlert === "function") {
          const o2 = window.layoutApi.showModalAlert;
          window.layoutApi.showModalAlert = function (msg, title) { push("alert", { text: (title || "") + ": " + (msg || "") }); return o2.apply(this, arguments); };
        }
      } catch (e) {}
      window.__harkNotifyHook = true;
    }).catch(() => {});
  }
  const readNotes = async () => await page.evaluate(() => (window.__harkNotes || []).slice(-12)).catch(() => []);

  async function setFields() {
    for (let attempt = 0; attempt < 3; attempt++) {
      await setVal("#send_order_txtCount", out.qty);
      await setVal("#send_order_txtPrice", intended);
      await page.waitForTimeout(250);
      const c = (await readVal("#send_order_txtCount")).replace(/[,\s]/g, "");
      const p = (await readVal("#send_order_txtPrice")).replace(/[,\s]/g, "");
      out.count_ok = c === String(out.qty);
      out.price_ok = String(p) === String(intended);
      if (out.count_ok && out.price_ok) return true;
    }
    return false;
  }

  // ---- 1) ticket side (buy/sell) -----------------------------------------------------------------------
  const buttonName = side === "sell" ? "فروش" : "خرید";
  let bs = await sendBtnState();
  if (bs.exists && !bs.onTop) { await installNotifyHook(); out.pre_overlays = await clearOverlays(); bs = await sendBtnState(); }
  if (bs.exists && !bs.sideOk) {
    await page.locator(`.ordertabs.orderside${sideId}:visible, .orderside${sideId}:visible`).first()
      .click({ timeout: 4000 }).catch(() => {});
    await page.waitForTimeout(600);
    bs = await sendBtnState();
    if (!bs.sideOk) {   // the panel's own API (same function the tab calls)
      await page.evaluate((s) => { try { if (s === 86) SendOrderApi.focusSellPriceTxt(); else SendOrderApi.focusBuyPrice(); } catch (e) {} }, sideId);
      await page.waitForTimeout(600);
      bs = await sendBtnState();
    }
    if (bs.sideOk && !(await setFields())) {
      out.message = `field_mismatch_after_side intended=${intended} price_ok=${out.price_ok} count_ok=${out.count_ok}`;
      emit(out); await ctx.close(); return;
    }
  }
  out.send_button = bs;
  if (!bs.exists || !bs.sideOk) {
    out.message = !bs.exists ? "send_button_not_found" : `side_not_selected want=${buttonName} got=${bs.text}`;
    emit(out); await ctx.close(); return;
  }

  // ---- 2) duplicate guard: a live order for this isin + side today means it is already placed -------------
  const pre = await brokerOrders();
  out.pre_check = { today_ok: pre.today.ok, open_ok: pre.open.ok };
  const preMine = mineOrders(pre);
  const preIds = new Set(preMine.map((o) => String(o.orderid)));
  const liveMine = preMine.filter(isLiveOrder);
  out.broker_existing = liveMine.map((o) => ({ orderid: String(o.orderid), qty: o.qunatity, price: o.orderprice,
                                               time: o.time, status: String(o.status || "").trim(), executed: o.excuted }));
  if (liveMine.length) {
    const o = liveMine[0];
    out.duplicate_guard = true;
    out.placed_orderid = String(o.orderid);
    out.placed_price = parseFloat(o.orderprice) || null;
    out.submitted = process.env.FLOW_DRY !== "1";
    out.message = `already_at_broker (OrderId=${o.orderid}, qty=${o.qunatity}, ${o.time}) - not sent again`;
    emit(out); await ctx.close(); return;
  }
  if (!pre.today.ok && !pre.open.ok) {
    // we cannot prove there is no earlier order -> do not risk a duplicate
    out.message = "broker_orders_unreadable - not sent (duplicate guard)";
    emit(out); await ctx.close(); return;
  }

  // ---- 2b) does the broker ask a caution statement for this symbol? (ClientSideAlert types 1-6) ----------
  out.client_alert = await page.evaluate(async ({ api, isin }) => {
    try {
      const d = await (await fetch(api + "/Symbol/GetClientSideAlert", { credentials: "include" })).json();
      const x = (d.Data || []).find((a) => a.SymbolISIN === isin);
      return x ? { type: x.ClientSideAlert, title: String(x.ClientSideAlertTitle || "").slice(0, 80) } : null;
    } catch (e) { return { err: String(e).slice(0, 60) }; }
  }, { api: API, isin }).catch(() => null);
  let ACCEPT_CAUTION = false;   // config.json broker.accept_caution_statement (default false: needs the user's OK)
  try { ACCEPT_CAUTION = JSON.parse(fs.readFileSync(path.join(BASE, "config.json"), "utf8")).broker?.accept_caution_statement === true; } catch (e) {}
  out.accept_caution = ACCEPT_CAUTION;

  // ---- 3) nothing may cover the send button --------------------------------------------------------------
  await installNotifyHook();
  out.overlays = [];
  for (let k = 0; k < 3; k++) {
    bs = await sendBtnState();
    if (bs.onTop) break;
    const cl = await clearOverlays();
    out.overlays.push({ cover: bs.cover, ...cl });
    if (cl.blocked) break;
  }
  bs = await sendBtnState();
  out.send_button = bs;
  if (!bs.onTop) {
    out.message = "send_button_covered: " + ((bs.cover && bs.cover.text) || (bs.cover && bs.cover.id) || "?").slice(0, 120);
    emit(out); await ctx.close(); return;
  }

  // ---- 4) precise send time (Hark fix #1) ---------------------------------------------------------------
  // FLOW_AT_EPOCH_MS = the OS-clock epoch (ms) at which the click must happen, e.g. 08:45:01.000 Tehran.
  const atMs = parseInt(process.env.FLOW_AT_EPOCH_MS || "0", 10);
  if (atMs > 0) {
    const lead = atMs - Date.now();
    out.waited_ms = Math.max(0, lead);
    if (lead > 15 * 60 * 1000) {
      out.message = "send_time_too_far";
      emit(out); await ctx.close(); return;
    }
    while (Date.now() < atMs - 2500) await page.waitForTimeout(Math.min(250, atMs - 2500 - Date.now()));
    // the panel may have re-rendered (or a dialog popped up) while we waited
    await setVal("#send_order_txtCount", out.qty);
    await setVal("#send_order_txtPrice", intended);
    bs = await sendBtnState();
    if (!bs.onTop) { await clearOverlays(); bs = await sendBtnState(); }
    if (!bs.onTop || !bs.sideOk) {
      out.send_button = bs;
      out.message = "send_button_covered_at_send_time: " + ((bs.cover && bs.cover.text) || bs.text || "?").slice(0, 120);
      emit(out); await ctx.close(); return;
    }
    while (Date.now() < atMs - 30) await page.waitForTimeout(Math.min(250, Math.max(1, atMs - Date.now() - 20)));
    while (Date.now() < atMs) { /* spin the last few ms */ }
  }
  if (process.env.FLOW_DRY === "1") {
    out.click_epoch_ms = Date.now();          // rehearsal: when the click WOULD happen
    out.message = "dry-run: form verified, send button on top, order NOT submitted" +
      (out.client_alert && out.client_alert.type ? ` (broker will ask caution statement type ${out.client_alert.type}; accept=${ACCEPT_CAUTION})` : "");
    emit(out); await ctx.close(); return;
  }

  // ---- 5) ONE click on the real send button -------------------------------------------------------------
  out.click_epoch_ms = Date.now();
  out.clicked = false;
  try {
    await page.locator("#send_order_btnSendOrder:visible").first().click({ timeout: 4000 });
    out.clicked = "mouse";
  } catch (e) {
    out.click_err = String(e).slice(0, 160);
    await page.waitForTimeout(1200);
    const anySend = out.calls.some((c) => /Order\/Post|SendOrder|SendMultipleOrders/i.test(c.req));
    const st = anySend ? { onTop: false } : await sendBtnState();
    if (anySend) out.clicked = "mouse_threw_but_sent";
    else if (st.onTop && st.sideOk) {           // nothing covers it: the panel's own handler, still one click
      out.clicked = await page.evaluate(() => {
        const b = document.querySelector("#send_order_btnSendOrder"); if (!b) return false; b.click(); return "js";
      }).catch(() => false);
    }
  }
  if (!out.clicked) {
    out.message = "send_click_failed";
    emit(out); await ctx.close(); return;
  }
  // order confirm dialog (only when the broker setting DontShowOrderConfirm is off)
  for (let i = 0; i < 6; i++) {
    await page.waitForTimeout(250);
    const conf = await page.evaluate(() => {
      const m = document.getElementById("sendorder_confirmModal");
      const b = document.getElementById("sendorder_ModalConfirm_btnSendOrder");
      if (!m || !b || getComputedStyle(m).display === "none") return false;
      b.click(); return true;
    }).catch(() => false);
    if (conf) { out.confirm_modal = "confirmed"; break; }
  }

  // ---- 5b) caution statement (#modal-index) instead of an order: the panel returned BEFORE any request -----
  const isSendCall = (c) => /Order\/Post|SendOrder|SendMultipleOrders/i.test(c.req);
  await page.waitForTimeout(700);
  const cautionModal = async () => await page.evaluate(() => {
    const vis = (e) => !!e && e.getBoundingClientRect().width > 0 && getComputedStyle(e).display !== "none";
    const m = document.getElementById("modal-index"), ma = document.getElementById("message_alert");
    if (!vis(m) || !vis(ma)) return null;
    return { title: ((document.getElementById("modal-title") || {}).innerText || "").trim().slice(0, 80),
             text: ((document.getElementById("divMessage") || {}).innerText || "").replace(/\s+/g, " ").trim().slice(0, 160) };
  }).catch(() => null);
  let cm = await cautionModal();
  if (cm && !out.calls.some(isSendCall)) {
    out.caution_modal = cm;
    if (ACCEPT_CAUTION) {
      // user-approved (2026-11-29, permanent for all symbols 2026-12-01): tick «متن فوق را مطالعه کرده و با آن
      // موافقم» + «تایید», then the ONE real send click.  Hark 2026-12-01 fix: Playwright .check() on the
      // hidden/custom checkbox silently failed (شغدیر caution_statement_not_accepted), and the page's own
      // Agree() throws half-way when #tick is missing -> do it in the page: tick, Agree(), then finish Agree's
      // work ourselves (save LastOrderInfo for today, tick #sendorder_chbxAgreement, hide the modal).
      out.caution_accept = await page.evaluate(() => {
        const r = { steps: [] };
        const cbs = Array.from(document.querySelectorAll("[id='modalCheckboxAgreement']"));
        for (const c of cbs) {
          if (!c.checked) { c.checked = true; try { c.dispatchEvent(new Event("change", { bubbles: true })); } catch (e) {} }
        }
        r.steps.push("ticked:" + cbs.length);
        try { if (typeof Agree === "function") { Agree(); r.steps.push("Agree()"); } }
        catch (e) { r.steps.push("Agree_err:" + String(e).slice(0, 80)); }
        try {
          const today = new Date().toLocaleDateString();
          let d = []; try { d = JSON.parse(localStorage.getItem("LastOrderInfo") || "[]") || []; } catch (e) { d = []; }
          d = d.filter((x) => x && x.date == today);
          if (!d.some((x) => x.isin == window.isin && x.orderSide == window.orderSide && x.userName == window.UserName)) {
            d.push({ orderSide: window.orderSide, isin: window.isin, date: today, userName: window.UserName });
            localStorage.setItem("LastOrderInfo", JSON.stringify(d));
          }
          r.steps.push("saved_today");
        } catch (e) { r.steps.push("save_err:" + String(e).slice(0, 60)); }
        document.querySelectorAll("[id='sendorder_chbxAgreement']").forEach((c) => { c.checked = true; });
        const m = document.getElementById("modal-index");
        if (m && getComputedStyle(m).display !== "none") { m.style.display = "none"; r.steps.push("hid_modal"); }
        return r;
      }).catch((e) => ({ err: String(e).slice(0, 120) }));
      await page.waitForTimeout(800);
      cm = await cautionModal();
      if (cm || out.calls.some(isSendCall)) {
        out.message = "caution_statement_not_accepted: " + (out.caution_modal.title || "");
        await page.evaluate(() => { try { closeModal(); } catch (e) {} });
        emit(out); await ctx.close(); return;
      }
      out.caution_accepted = true;
      await setVal("#send_order_txtCount", out.qty);
      await setVal("#send_order_txtPrice", intended);
      const st2 = await sendBtnState();
      if (!st2.onTop || !st2.sideOk) { out.message = "send_button_covered_after_caution"; emit(out); await ctx.close(); return; }
      await page.locator("#send_order_btnSendOrder:visible").first().click({ timeout: 4000 }).catch(() => {});
      out.clicked = out.clicked + "+after_caution";
      await page.waitForTimeout(700);
    } else {
      // decline it so it does not cover the button for the next orders (this blocked 22 orders on 2026-11-29)
      await page.locator("#modal-index .btn-cancel:visible").first().click({ timeout: 3000 })
        .catch(async () => { await page.evaluate(() => { try { closeModal(); } catch (e) {} }); });
      out.message = "caution_statement_required: " + (out.caution_modal.title || "?") +
                    " - not sent (set config broker.accept_caution_statement=true only with the user's OK)";
      emit(out); await ctx.close(); return;
    }
  }

  // ---- 6) the broker's answer: API response (Order/Post or Customer/SendOrder) + toasts -------------------
  const isSend = isSendCall;
  for (let i = 0; i < 40 && !out.calls.some(isSend); i++) await page.waitForTimeout(250);
  for (const c of out.calls.filter(isSend)) {
    try {
      const d = JSON.parse(c.body);
      out.api = { status: c.status, ok: d.IsSuccessfull, msg: d.MessageDesc || d.MessageCode || null,
                  orderid: d.Data && d.Data.OrderId != null ? String(d.Data.OrderId) : null };
      if (d.IsSuccessfull && d.Data && Number(d.Data.OrderId) > 0) {
        out.submitted = true;
        out.placed_orderid = String(d.Data.OrderId);
        out.message = `سفارش با موفقیت ثبت شد (OrderId=${out.placed_orderid})`;
      } else if (d.IsSuccessfull === false) {
        out.message = "broker_rejected: " + String(d.MessageDesc || d.MessageCode || "IsSuccessfull=false");
      }
    } catch (e) { out.api = { status: c.status, raw: String(c.body || "").slice(0, 160) }; }
  }
  if (!out.calls.some(isSend)) out.api = { none: true };

  // ---- 7) proof: a NEW order for this isin + side in today's / open orders --------------------------------
  for (let i = 0; i < 8; i++) {
    await page.waitForTimeout(i === 0 ? 1500 : 2000);
    const post = await brokerOrders();
    const fresh = mineOrders(post).filter((o) => !preIds.has(String(o.orderid)));
    if (fresh.length) {
      const o = fresh.find(isLiveOrder) || fresh[0];
      out.placed_orderid = String(o.orderid);
      out.placed_price = parseFloat(o.orderprice) || null;
      out.broker_status = String(o.status || "").trim() + (o.errorcode ? " err=" + o.errorcode : "");
      if (isLiveOrder(o)) {
        out.submitted = true;
        if (!/موفقیت/.test(out.message || "")) out.message = `ثبت شد (تأیید از سفارشات امروز، OrderId=${out.placed_orderid})`;
      } else {
        out.submitted = false;
        out.message = "broker_rejected_order: " + out.broker_status;
      }
      if (out.intended_price && out.placed_price && Math.abs(out.placed_price - out.intended_price) > 0.5) {
        out.mismatch = { intended: out.intended_price, placed: out.placed_price };
      }
      break;
    }
    if (out.api && out.api.ok === false) break;   // definitive reject, nothing will appear
  }
  out.notes = await readNotes();
  if (!out.submitted && !out.message) {
    const err = (out.notes || []).filter((n) => n.type === "error" || n.kind === "alert").map((n) => n.text).join(" | ");
    out.message = err ? "broker_notice: " + err.slice(0, 200)
                      : (out.api && out.api.ok ? "sent_unconfirmed (api ok, no order in today's list)" : "no_order_response");
  }
  if (!out.submitted) {
    try {
      const dir = path.join(BASE, "state", "flow_shots");
      fs.mkdirSync(dir, { recursive: true });
      out.screenshot = path.join(dir, `${Date.now()}_${side}_${String(isin || "x")}.png`);
      await page.screenshot({ path: out.screenshot, timeout: 8000 });
    } catch (e) { out.screenshot_err = String(e).slice(0, 80); }
  }
  emit(out);
  await ctx.close();
})();
