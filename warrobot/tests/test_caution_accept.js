const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch({ channel: "chrome", headless: true });
  const page = await b.newPage();
  const errs = []; page.on("pageerror", e => errs.push(String(e).slice(0, 100)));
  await page.route("https://caution.test/**", r => r.fulfill({ status: 200, contentType: "text/html; charset=utf-8", body: "<html><body><input type=\"checkbox\" id=\"sendorder_chbxAgreement\"><div id=\"LIVE\"></div>\n<script>window.isin=\"IRO1PGDR0001\";window.orderSide=65;window.UserName=\"u1\";function Notify(){};function translate(x){return x};\nlocalStorage.setItem(\"LastOrderInfo\",JSON.stringify([{orderSide:\"65\",isin:\"IRO1PGDR0001\",date:\"11/29/2026\",userName:\"u1\"}]));</script>\n<style>#modalCheckboxAgreement{opacity:0;position:absolute;width:0;height:0}</style>\n<div class=\"modal-index\" id=\"modal-index\" style=\"display:block\"> <div class=\"modal-dialog\" role=\"document\"> <div class=\"modal-content\"> <div class=\"modal-header\"> <span class=\"tp-icon menuitem\" id=\"modal-icon\"></span> <h5 class=\"modal-title\" id=\"modal-title\"></h5> <button type=\"button\" class=\"close\" data-dismiss=\"modal\" aria-label=\"close\" onclick=\"closeNewModal()\"> <span aria-hidden=\"true\">×</span> </button> </div> <div class=\"modal-body\" id=\"modal-body\"> <div id=\"message_alert\"> <div class=\"content_check\"> <div id=\"divMessage\" style=\"margin-bottom:15px;line-height:3em\"></div> <label class=\"label--checkbox\"> <input type=\"checkbox\" class=\"agreement-checkbox\" id=\"modalCheckboxAgreement\" onchange=\"changestatus()\"> <span class=\"spanText\">متن فوق را مطالعه کرده و با آن موافقم.</span> </label> <div class=\"d-flex align-item-center justify-content-end\"> <div class=\"tp-3d-bu-re btn-cancel tp-pa-rl-10 text-center btn-close\" style=\"margin-left:15px; order:0\" onclick=\"closeModal()\">انصراف</div> <div class=\"tp-3d-bu-bl tp-pa-rl-10 ng-binding btn-popup okAgreement\" onclick=\"Agree()\">تایید</div> </div> </div> <script> var agreementCheckBoxGlobal = document.getElementById(\"sendorder_chbxAgreement\"); function Agree() { var chbxAgreement = document.getElementById('modalCheckboxAgreement'); if (chbxAgreement.checked == true) { saveLastOrderInfo(window.orderSide, window.isin) Notify({ type: 'success', text: translate(\"تایید شد\") }); var modal = document.getElementById(\"modal-index\"); modal.style.display = \"none\"; document.getElementById(\"tick\").style.display = \"inline-block\"; agreementCheckBoxGlobal.checked = true; } else if (chbxAgreement.checked == false) { document.querySelector('.spanText').style.textDecoration = \"underline red\"; } } function saveLastOrderInfo(orderSide, isin) { var jsonStr = localStorage.getItem(\"LastOrderInfo\"); var newItem = { orderSide: orderSide, isin: isin, date: new Date().toLocaleDateString(), userName: window.UserName } var data = []; if (jsonStr) { data = JSON.parse(jsonStr); if (data?.length > 0) { data = data.filter(x => x.date == new Date().toLocaleDateString()) const index = data.findIndex(x => x.isin == isin && x.orderSide == orderSide && x.userName == window.UserName) if (index == -1) data.push(newItem) } } else { data.push(newItem) } localStorage.setItem(\"LastOrderInfo\", JSON.stringify(data)) } function changestatus() { var chbxAgreement = document.getElementById('modalCheckboxAgreement'); if (chbxAgreement.checked == true) { document.querySelector('.okAgreeme</body></html>" }));
  await page.goto("https://caution.test/");
  const before = await page.evaluate(() => ({ modal: getComputedStyle(document.getElementById("modal-index")).display, AgreeType: typeof Agree }));
  // old method (what failed live):
  await page.locator("#modalCheckboxAgreement").check({ timeout: 3000, force: true }).catch(e => errs.push("old_check: " + String(e).slice(0, 120)));
  const oldState = await page.evaluate(() => document.getElementById("modalCheckboxAgreement").checked);
  await page.evaluate(() => { document.getElementById("modalCheckboxAgreement").checked = false; });
  const acc = await page.evaluate(() => {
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
  const after = await page.evaluate(() => ({ modal: getComputedStyle(document.getElementById("modal-index")).display,
    chbx: document.getElementById("sendorder_chbxAgreement").checked, modalCb: document.getElementById("modalCheckboxAgreement").checked,
    LastOrderInfo: localStorage.getItem("LastOrderInfo"), today: new Date().toLocaleDateString() }));
  const ok = after.modal === "none" && after.chbx && after.modalCb && after.LastOrderInfo.includes(after.today);
  console.log(JSON.stringify({ TEST: ok ? "PASS" : "FAIL", before, old_check_left_checked: oldState, acc, after, errs }));
  await b.close();
})().catch(e => { console.log("ERR " + e); process.exit(1); });
