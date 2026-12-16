# Hark idle-cash deploy test: War2 plan_now OLD (backup copy) vs NEW (live) on identical live inputs; no orders,
# no browser, no state writes. usage: python cmp.py <old|new> <out.json>
import json, os, sys, importlib, tempfile
from datetime import datetime
from pathlib import Path
os.environ["FLOW_DRY"] = "1"
WAR = Path(r"C:\Users\Administrator\Desktop\DeepSeek DeskTop\WarRobot")
B = WAR / "backups" / "pre_idlecash_20261216_2338"
mode, out = sys.argv[1], sys.argv[2]
code = B / "WAR" if mode == "old" else WAR
sys.path[:0] = [str(code), str(WAR), str(WAR / "src"), str(WAR.parent / "Tse2" / "orderflow"), str(WAR.parent / "TeseRobot" / "src")]
os.chdir(WAR)
import fund_ledger as FL, fund_orders as FO
assert Path(FO.__file__).parent == code and Path(FL.__file__).parent == code, (FO.__file__, FL.__file__)
tmp = Path(tempfile.mkdtemp())
for m, attrs in ((FL, {"BASE": WAR, "STATE": WAR / "state", "LEDGER": WAR / "state" / "fund_positions.json",
                       "FSTATE": WAR / "state" / "fund_state.json"}),
                 (FO, {"BASE": WAR, "STATE": WAR / "state", "PLAN": WAR / "state" / "fund_plan.json",
                       "OLOG": WAR / "state" / "fund_orders.jsonl", "ORDERS_LOG": WAR / "state" / "orders_log.jsonl",
                       "RUN": tmp / "run.json"})):
    for k, v in attrs.items():
        setattr(m, k, v)
# broker snapshot = tonight's pnl.json positions (portfolio.json is empty after the session), stamped "now"
pnl = json.loads((WAR / "state" / "pnl.json").read_text(encoding="utf-8-sig"))
POS = {FL.norm(r["symbol"]): {"qty": float(r["qty"]), "value": float(r.get("value") or 0),
                              "price": float(r.get("price") or 0)} for r in pnl["positions"] if float(r.get("qty") or 0) > 0}
NOW = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
FI = {}
if mode == "new":
    import idle_cash as IC
    sel = IC.selected()
    # simulated sleeve holdings for scenario S3: the 1,300 m rial parked equally in the selected funds
    for f in sel:
        FI[f["sym"]] = {"qty": 26000.0, "value": 260_000_000.0, "price": 10000.0}
scen = {"S1_cash_10.9m": (10_887_903, POS), "S2_cash_1346m": (1_346_104_023, POS)}
if FI:
    scen["S3_1300m_in_sleeve"] = (46_104_023, dict(POS, **FI))
px = dict(buy_px=lambda s, r: (int(r), "test"), sell_px=lambda s, r, floor_share=0.0: (int(r), "test"),
          stop_px=lambda s, r: (int(r * 0.97), "test"), halted_fn=lambda s: {"halted": s in ("فزرین",), "code": "IS"},
          bought_today=set(), sold_afran_today=False)
res = {"mode": mode, "code": str(code), "hash": {}}
for name, (cash, pos) in scen.items():
    FL.positions_snapshot = (lambda p: (lambda: (NOW, p)))(pos)
    ref = {s: v["price"] for s, v in pos.items()}
    p = FO.plan_now(cash, [], ref_close=lambda s: ref.get(s) or 1000.0, **px)
    keep = {k: p.get(k) for k in ("per_name", "target", "new_rebalance", "afran_sell", "stop_sells", "sells", "buys",
                                  "waiting_for_cash", "skipped_halted", "notes", "spendable")}
    keep["capital"] = {k: p["capital"].get(k) for k in ("total", "afran_target", "stock_budget", "fund_value", "fund",
                                                        "idle_value", "idle")}
    if mode == "new":
        plan = json.loads((WAR / "state" / "fund_plan.json").read_text(encoding="utf-8"))
        d = IC.decide(p, cash, plan, NOW, pos, [], FO.tehran_day(), {"buy": set(), "sell": set()}, FO.plan_is_fresh(plan),
                      21, dict(IC.config(), enabled=True), IC.load_state(), halted_fn=FO._halt_state)
        keep["idle_decision"] = {k: d.get(k) for k in ("phase", "sessions_left", "idle", "buffer", "halted_cash_kept",
                                                       "buys", "sells", "notes")}
    res[name] = keep
Path(out).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print("written", out)
