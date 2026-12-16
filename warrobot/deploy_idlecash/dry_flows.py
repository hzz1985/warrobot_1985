# Hark idle-cash deploy test: sleeve decisions on simulated scenarios + flow.js DRY (FLOW_DRY=1: form filled and
# verified, never clicked) for one fixed-income ETF buy and one sell. No real order; sleeve state is not written.
import json, os, sys
from datetime import datetime
from pathlib import Path
os.environ["FLOW_DRY"] = "1"
WAR = Path(r"C:\Users\Administrator\Desktop\DeepSeek DeskTop\WarRobot")
os.chdir(WAR); sys.path.insert(0, str(WAR))
import fund_ledger as FL, fund_orders as FO, idle_cash as IC
pnl = json.loads((WAR / "state" / "pnl.json").read_text(encoding="utf-8-sig"))
POS = {FL.norm(r["symbol"]): {"qty": float(r["qty"]), "value": float(r.get("value") or 0), "price": float(r.get("price") or 0)}
       for r in pnl["positions"] if float(r.get("qty") or 0) > 0}
NOW = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
plan = json.loads((WAR / "state" / "fund_plan.json").read_text(encoding="utf-8"))
cfg = dict(IC.config(), enabled=True)
st = IC.load_state()
day = FO.tehran_day()
out = {}
def war2(cash, pos):
    FL.positions_snapshot = lambda: (NOW, pos)
    ref = {s: v["price"] for s, v in pos.items()}
    return FO.plan_now(cash, [], ref_close=lambda s: ref.get(s) or 1000.0, bought_today=set(), sold_afran_today=False)
# A) Saturday-like: 1,346 m rial cash, War2 holdings as tonight, real halt check, real fund prices
pA = war2(1_346_104_023, POS)
dA = IC.decide(pA, 1_346_104_023, plan, NOW, POS, [], day, {"buy": set(), "sell": set()}, FO.plan_is_fresh(plan), 21, cfg, st,
               halted_fn=FO._halt_state)
out["A_buy"] = {"war2_buys": [b["symbol"] for b in pA["buys"]], "war2_halted": pA.get("skipped_halted"),
                "war2_waiting": pA.get("waiting_for_cash"), **{k: dA.get(k) for k in ("phase", "sessions_left", "idle", "buys", "notes")}}
# B) two sessions before the rebalance with the sleeve holding A's buys
own = {b["symbol"]: {"qty": b["qty"], "last_buy_day": "2026-12-19"} for b in dA.get("buys") or []}
posB = dict(POS, **{b["symbol"]: {"qty": b["qty"], "value": b["qty"] * b["price"], "price": b["price"]} for b in dA.get("buys") or []})
planB = dict(plan, sessions_since_rebalance=19)
pB = war2(40_000_000, posB)
dB = IC.decide(pB, 40_000_000, planB, NOW, posB, [], "2026-12-23", {"buy": set(), "sell": set()}, True, 21, cfg,
               dict(st, owned=own), halted_fn=FO._halt_state)
out["B_sell_before_rebalance"] = {"war2_per_name_A": pA["per_name"], "war2_per_name_B": pB["per_name"],
                                  "total_A": pA["capital"]["total"], "total_B": pB["capital"]["total"],
                                  **{k: dB.get(k) for k in ("phase", "sessions_left", "sells", "notes")}}
# C) rebalance run itself
dC = IC.decide(dict(pB, new_rebalance=True), 40_000_000, dict(plan, action="rebalance"), NOW, posB, [], "2026-12-27",
               {"buy": set(), "sell": set()}, True, 21, cfg, dict(st, owned=own))
out["C_rebalance_run"] = {"phase": dC["phase"], "n_sells": len(dC["sells"])}
# D) War2 waits for cash (a missing name, little cash) -> partial sale
posD = {s: v for s, v in posB.items() if s != "وصنا"}
pD = war2(40_000_000, posD)
dD = IC.decide(pD, 40_000_000, plan, NOW, posD, [], "2026-12-21", {"buy": set(), "sell": set()}, True, 21, cfg,
               dict(st, owned=own), halted_fn=FO._halt_state)
out["D_war2_waits"] = {"war2_waiting": pD.get("waiting_for_cash"), **{k: dD.get(k) for k in ("phase", "war2_need", "sells")}}
# flow.js DRY: one buy, one sell
flows = []
if dA.get("buys"):
    flows.append(FO._send_idle(dA["buys"][0], dry=True))
if dB.get("sells"):
    flows.append(FO._send_idle(dB["sells"][-1], dry=True))
out["flows_dry"] = [{k: r.get(k) for k in ("side", "symbol", "isin", "qty", "price", "dry", "submitted", "message")} for r in flows]
out["sleeve_state_unchanged"] = IC.load_state().get("owned") in (None, {})
Path(os.environ["TEMP"], "hk_idle_dry.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False, default=str)[:6000])
