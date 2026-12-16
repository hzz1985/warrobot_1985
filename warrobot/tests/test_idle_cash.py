"""Idle-cash sleeve (idle_cash.py) + its War2 isolation. Hermetic: temp folders, fake TSETMC, no browser, no order."""
import json, sys, tempfile, unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import fund_ledger as FL    # noqa: E402
import fund_orders as FO    # noqa: E402
import idle_cash as IC      # noqa: E402

NOW = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
TEN = ["الف", "ب", "پ", "ت", "ث", "ج", "چ", "ح", "خ", "د"]
FUND = {"enabled": True, "mode": "replace", "manage_afran": True, "afran_share": 1 / 3, "live_orders": True,
        "min_trade_rial": 50e6, "topup_drift": 0.25, "afran_min_excess_pct": 0.02, "name": "War2",
        "stop_fixed_pct": 15, "n_hold": 10, "rebalance_sessions": 21}
IDLE = {"enabled": True}
FI = [{"sym": s, "ins": str(1000 + i), "isin": f"IRT3TST{i}0001", "name": s + " -د"}
      for i, s in enumerate(["پاسارگاد", "یاقوت", "کارا", "فیروزا", "آوند", "سپر"])]
PX = dict(buy_px_fn=lambda f: (10000, "test"), sell_px_fn=lambda f: (9990, "test"))


class Box:
    """temp WarRobot folder with config, state, broker snapshot; patches FL / FO / IC paths."""

    def __init__(self, positions, cash, plan=None, idle_cfg=None, istate=None, snap_at=NOW, fund_state=None):
        d = self.d = Path(tempfile.mkdtemp())
        cfg = {"strategy": {"version": "fund", "fund": FUND}}
        if idle_cfg is not None:
            cfg["strategy"]["idle_cash"] = idle_cfg
        (d / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        (d / "idle_cash_funds.json").write_text(json.dumps({"funds": FI}, ensure_ascii=False), encoding="utf-8")
        st = self.st = d / "state"
        (st / "webdata").mkdir(parents=True)
        (st / "webdata" / "portfolio.json").write_text(json.dumps(
            {"at": snap_at, "positions": [{"symbol": s, "qty": q, "price": px, "value": q * px, "avg_cost": px}
                                          for s, (q, px) in positions.items()]}, ensure_ascii=False), encoding="utf-8")
        (st / "webdata" / "balance.json").write_text(json.dumps({"at": NOW, "account_balance": cash}), encoding="utf-8")
        (st / "fund_state.json").write_text(json.dumps(fund_state or {"legacy_v3": [], "target": TEN,
                                                                      "last_rebalance_session": 20261125},
                                                       ensure_ascii=False), encoding="utf-8")
        (st / "fund_plan.json").write_text(json.dumps(plan or {"at": NOW, "action": "hold", "session": 20261216,
                                                               "sessions_since_rebalance": 15}, ensure_ascii=False),
                                           encoding="utf-8")
        if istate is not None:
            (st / "idle_cash_state.json").write_text(json.dumps(istate, ensure_ascii=False), encoding="utf-8")
        self.ps = [mock.patch.object(FL, "BASE", d), mock.patch.object(FL, "STATE", st),
                   mock.patch.object(FL, "LEDGER", st / "fund_positions.json"),
                   mock.patch.object(FL, "FSTATE", st / "fund_state.json"),
                   mock.patch.object(FO, "BASE", d), mock.patch.object(FO, "STATE", st),
                   mock.patch.object(FO, "PLAN", st / "fund_plan.json"),
                   mock.patch.object(FO, "OLOG", st / "fund_orders.jsonl"),
                   mock.patch.object(FO, "ORDERS_LOG", st / "orders_log.jsonl"),
                   mock.patch.object(FO, "RUN", st / "run.json"),
                   mock.patch.object(IC, "BASE", d), mock.patch.object(IC, "STATE", st),
                   mock.patch.object(IC, "FUNDS_FILE", d / "idle_cash_funds.json"),
                   mock.patch.object(IC, "ISTATE", st / "idle_cash_state.json"),
                   mock.patch.object(IC, "ILOG", st / "idle_cash.jsonl"),
                   mock.patch.object(IC, "SH_STATE", st / "idle_shadow_state.json"),
                   mock.patch.object(IC, "SH_CSV", st / "idle_shadow.csv")]

    def __enter__(self):
        for p in self.ps:
            p.start()
        return self

    def __exit__(self, *a):
        for p in self.ps:
            p.stop()


STOCKS = {s: (1000, 270000.0) for s in TEN}          # 10 x 270 m rial
SEL = {"selected": FI[:5], "selected_at_tehran": "2026-12-16 21:40"}
W2PX = dict(buy_px=lambda s, r: (1000, "t"), sell_px=lambda s, r, floor_share=0.0: (1000, "t"),
            ref_close=lambda s: 1000.0, stop_px=lambda s, r: (970, "t"), halted_fn=lambda s: {"halted": False},
            bought_today=set(), sold_afran_today=False)


def war2(cash, **kw):
    return FO.plan_now(cash, [], **{**W2PX, **kw})


def decide(p, cash, **kw):
    snap_at, snap = FL.positions_snapshot()
    plan = json.loads((FL.STATE / "fund_plan.json").read_text(encoding="utf-8"))
    args = dict(open_orders=[], today=datetime.now().strftime("%Y-%m-%d"), activity_today={"buy": set(), "sell": set()},
                plan_fresh=True, rebalance_sessions=21, cfg=IC.config(), st=IC.load_state(),
                halted_fn=lambda s: {"halted": False}, **PX)
    args.update(kw)
    return IC.decide(p, cash, plan, snap_at, snap, **args)


class Isolation(unittest.TestCase):
    def test_sleeve_is_cash_for_war2(self):
        """1.35 bn in cash vs the same 1.35 bn in sleeve funds: identical War2 total / per-name / buys."""
        with Box(STOCKS, 1_350_000_000, istate=SEL):
            a = war2(1_350_000_000)
        pos = dict(STOCKS, **{f["sym"]: (27_000, 10_000.0) for f in FI[:5]})
        with Box(pos, 0, istate=SEL):
            b = war2(0)
            self.assertNotIn("پاسارگاد", FL.fund_symbols())
            self.assertIn("پاسارگاد", FL.v3_excluded())
        self.assertEqual(a["capital"]["total"], b["capital"]["total"])
        self.assertEqual(a["per_name"], b["per_name"])
        self.assertEqual(a["capital"]["afran_target"], b["capital"]["afran_target"])
        self.assertEqual(sorted(b["capital"]["fund"]), sorted(TEN))
        self.assertEqual(b["capital"]["idle_value"], 1_350_000_000)
        self.assertEqual(a["buys"], b["buys"])
        self.assertEqual(b["sells"], [])

    def test_candidate_held_without_sleeve_state_still_excluded(self):
        pos = dict(STOCKS, **{"کارا": (100, 10_000.0)})
        with Box(pos, 0):
            self.assertNotIn("کارا", FL.capital()["fund"])
            self.assertIn("کارا", FL.capital()["idle"])

    def test_afran_never_in_sleeve(self):
        with Box(STOCKS, 0, istate={"selected": FI[:5] + [{"sym": "افران", "ins": "1", "isin": "IRT1AFRN0001"}],
                                    "owned": {"افران": {"qty": 5}}}):
            self.assertNotIn("افران", IC.universe_symbols())
            self.assertNotIn("افران", FL.idle_symbols())

    def test_war2_unchanged_without_sleeve_holdings(self):
        """no sleeve funds held: plan_now identical with and without the idle_cash section."""
        with Box(STOCKS, 300_000_000):
            a = war2(300_000_000)
        with Box(STOCKS, 300_000_000, idle_cfg=IDLE, istate=SEL):
            b = war2(300_000_000)
        for k in ("per_name", "buys", "sells", "afran_sell", "stop_sells", "notes"):
            self.assertEqual(a[k], b[k], k)
        self.assertEqual(a["capital"]["total"], b["capital"]["total"])


class Decide(unittest.TestCase):
    def test_buy_equal_parts(self):
        with Box(STOCKS, 1_350_000_000, idle_cfg=IDLE, istate=SEL):
            p = war2(1_350_000_000)
            self.assertEqual(p["buys"], [])
            d = decide(p, 1_350_000_000)
        self.assertEqual(d["phase"], "buy")
        self.assertEqual(len(d["buys"]), 5)
        self.assertEqual(len({b["qty"] for b in d["buys"]}), 1)
        tot = sum(b["qty"] * b["price"] for b in d["buys"])
        self.assertLess(tot, 1_350_000_000 * 0.995 - 20e6 - 13.5e6 + 1)
        self.assertGreater(tot, 1_250_000_000)
        self.assertTrue(all(b["reason"] == "idle_cash_buy" and b["isin"] for b in d["buys"]))

    def test_halted_fund_part_stays_cash(self):
        with Box(STOCKS, 1_350_000_000, idle_cfg=IDLE, istate=SEL):
            p = war2(1_350_000_000)
            d = decide(p, 1_350_000_000, halted_fn=lambda s: {"halted": s == "کارا", "code": "IS"})
        self.assertEqual(len(d["buys"]), 4)
        self.assertNotIn("کارا", [b["symbol"] for b in d["buys"]])

    def test_no_buy_close_to_rebalance(self):
        for k, ok in ((17, True), (18, False), (19, False)):
            plan = {"at": NOW, "action": "hold", "session": 1, "sessions_since_rebalance": k}
            with Box(STOCKS, 1_350_000_000, idle_cfg=IDLE, istate=SEL, plan=plan):
                d = decide(war2(1_350_000_000), 1_350_000_000)
            self.assertEqual(bool(d["buys"]), ok, k)

    def test_sell_all_before_rebalance(self):
        own = {f["sym"]: {"qty": 27000, "last_buy_day": "2026-12-19"} for f in FI[:5]}
        pos = dict(STOCKS, **{f["sym"]: (27_000, 10_000.0) for f in FI[:5]})
        for k, n in ((18, 0), (19, 5), (20, 5)):
            plan = {"at": NOW, "action": "hold", "session": 1, "sessions_since_rebalance": k}
            with Box(pos, 5_000_000, idle_cfg=IDLE, istate=dict(SEL, owned=own), plan=plan):
                d = decide(war2(5_000_000), 5_000_000)
            self.assertEqual(len(d["sells"]), n, k)
            if n:
                self.assertEqual(d["phase"], "sell_before_rebalance")
                self.assertTrue(all(s["qty"] == 27000 and s["reason"] == "idle_cash_sell" for s in d["sells"]))

    def test_sell_all_on_rebalance_run(self):
        own = {"یاقوت": {"qty": 100, "last_buy_day": "2026-12-01"}}
        pos = dict(STOCKS, **{"یاقوت": (100, 10_000.0)})
        with Box(pos, 0, idle_cfg=IDLE, istate=dict(SEL, owned=own)):
            d = decide({"new_rebalance": True, "capital": {"fund_value": 1}}, 0)
        self.assertEqual([(s["symbol"], s["qty"]) for s in d["sells"]], [("یاقوت", 100)])

    def test_only_owned_units_sold(self):
        own = {"یاقوت": {"qty": 100, "last_buy_day": "2026-12-01"}}
        pos = dict(STOCKS, **{"یاقوت": (250, 10_000.0), "کارا": (50, 10_000.0)})
        plan = {"at": NOW, "action": "hold", "session": 1, "sessions_since_rebalance": 20}
        with Box(pos, 0, idle_cfg=IDLE, istate=dict(SEL, owned=own), plan=plan):
            d = decide(war2(0), 0)
        self.assertEqual([(s["symbol"], s["qty"]) for s in d["sells"]], [("یاقوت", 100)])

    def test_owned_clipped_after_buy_day(self):
        st = {"owned": {"یاقوت": {"qty": 100, "last_buy_day": "2026-12-01"},
                        "کارا": {"qty": 100, "last_buy_day": "2099-01-01"}}}
        self.assertEqual(IC.owned(st, {"یاقوت": {"qty": 60}}, "2026-12-19"), {"یاقوت": 60, "کارا": 100})

    def test_sell_part_when_war2_waits(self):
        own = {f["sym"]: {"qty": 27000, "last_buy_day": "2026-12-01"} for f in FI[:5]}
        stocks = {s: v for s, v in STOCKS.items() if s != "د"}
        pos = dict(stocks, **{f["sym"]: (27_000, 10_000.0) for f in FI[:5]})
        with Box(pos, 10_000_000, idle_cfg=IDLE, istate=dict(SEL, owned=own)):
            p = war2(10_000_000)
            self.assertEqual(p["waiting_for_cash"], ["د"])
            d = decide(p, 10_000_000)
        self.assertEqual(d["phase"], "sell_for_war2")
        got = sum(s["qty"] * 10_000 for s in d["sells"])
        self.assertGreaterEqual(got, d["war2_need"])
        self.assertLess(got, 1_350_000_000 / 2)

    def test_no_buy_when_war2_busy_or_stale_snapshot(self):
        with Box({s: v for s, v in STOCKS.items() if s != "د"}, 1_350_000_000, idle_cfg=IDLE, istate=SEL):
            p = war2(1_350_000_000)
            self.assertTrue(p["buys"])
            self.assertEqual(decide(p, 1_350_000_000)["buys"], [])
        old = (datetime.now() - timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
        with Box(STOCKS, 1_350_000_000, idle_cfg=IDLE, istate=SEL, snap_at=old):
            self.assertEqual(decide(war2(1_350_000_000), 1_350_000_000)["buys"], [])
        with Box({}, 1_350_000_000, idle_cfg=IDLE, istate=SEL):           # empty snapshot (logged out)
            self.assertEqual(decide(war2(1_350_000_000), 1_350_000_000)["buys"], [])

    def test_no_second_buy_same_day_and_minimum(self):
        with Box(STOCKS, 1_350_000_000, idle_cfg=IDLE, istate=SEL):
            d = decide(war2(1_350_000_000), 1_350_000_000, activity_today={"buy": {"کارا"}, "sell": set()})
            self.assertEqual(d["buys"], [])
        with Box(STOCKS, 90_000_000, idle_cfg=IDLE, istate=SEL):
            self.assertEqual(decide(war2(90_000_000), 90_000_000)["buys"], [])

    def test_halted_war2_cash_not_parked(self):
        stocks = {s: v for s, v in STOCKS.items() if s != "د"}
        with Box(stocks, 400_000_000, idle_cfg=IDLE, istate=SEL):
            p = war2(400_000_000, halted_fn=lambda s: {"halted": s == "د", "code": "IS"})
            self.assertEqual(p["buys"], [])
            d = decide(p, 400_000_000)
        kept = p["skipped_halted"][0]["cash_kept"]
        self.assertAlmostEqual(d["idle"], 400e6 * 0.995 - kept - (20e6 + 4e6), delta=2)

    def test_disabled_by_default(self):
        with Box(STOCKS, 1_350_000_000, istate=SEL):
            self.assertFalse(IC.config()["enabled"])
            self.assertFalse(decide(war2(1_350_000_000), 1_350_000_000)["enabled"])


class Shadow(unittest.TestCase):
    def fake(self, n, up=True, eq_ret=0.01, fi_ret=0.001):
        lim = {"n": n}
        days = [20260101 + i for i in range(100)]

        def rows(r):
            out, p = [], 100.0
            for d in days[:lim["n"]]:
                out.append({"dEven": d, "pClosing": p * (1 + r), "priceYesterday": p, "zTotTran": 5, "qTotCap": 1e9,
                            "pDrCotVal": p})
                p *= 1 + r
            return {"closingPriceDaily": out}

        def get(url, timeout=20, tries=2):
            if "GetIndexB2History" in url:
                return {"indexB2": [{"dEven": d, "xNivInuClMresIbs": (1000 + i * (5 if up else -5))}
                                    for i, d in enumerate(days[:lim["n"]])]}
            if IC.EQUITY_FUND["ins"] in url:
                return rows(eq_ret)
            return rows(fi_ret)
        return get, lim

    def test_start_then_daily_rows(self):
        get, lim = self.fake(70, up=True)
        with Box(STOCKS, 0, istate=SEL):
            r1 = IC.shadow_update(get=get, st_sel=FI[:5])
            self.assertEqual(r1["holding"], "equity")
            lim["n"] = 80
            r2 = IC.shadow_update(get=get, st_sel=FI[:5])
            self.assertEqual(r2["rows"], 10)
            self.assertAlmostEqual(r2["value"], r1["value"] * 1.01 ** 10, delta=10)
            lines = (IC.SH_CSV).read_text(encoding="utf-8-sig").splitlines()
            self.assertEqual(len(lines), 1 + 1 + 10)
            r3 = IC.shadow_update(get=get, st_sel=FI[:5])
            self.assertTrue(r3.get("unchanged"))

    def test_switch_costs(self):
        get, days = self.fake(80, up=False)
        with Box(STOCKS, 0, istate=SEL):
            r = IC.shadow_update(get=get, st_sel=FI[:5])
            self.assertEqual(r["holding"], "fixed_income")
            self.assertAlmostEqual(r["value"], 1e9 * (1 - IC.FEE_FI), delta=1)

    def test_signal_flip_executes_next_session_with_cost(self):
        lim = {"n": 70}
        days = [20260101 + i for i in range(100)]

        def lvl(i):                       # rising until session 70, then a crash below the 50-session average
            return 1000 + i * 5 if i < 70 else 600

        def get(url, timeout=20, tries=2):
            if "GetIndexB2History" in url:
                return {"indexB2": [{"dEven": d, "xNivInuClMresIbs": lvl(i)} for i, d in enumerate(days[:lim["n"]])]}
            return {"closingPriceDaily": [{"dEven": d, "pClosing": 100, "priceYesterday": 100, "zTotTran": 5,
                                           "qTotCap": 1e9} for d in days[:lim["n"]]]}
        with Box(STOCKS, 0, istate=SEL):
            r1 = IC.shadow_update(get=get, st_sel=FI[:5])
            self.assertEqual(r1["holding"], "equity")
            lim["n"] = 71
            r2 = IC.shadow_update(get=get, st_sel=FI[:5])      # crash day: still equity, switch pending
            self.assertEqual((r2["holding"], r2["pending"], r2["switches"]), ("equity", "fixed_income", 0))
            lim["n"] = 72
            r3 = IC.shadow_update(get=get, st_sel=FI[:5])
            self.assertEqual((r3["holding"], r3["switches"]), ("fixed_income", 1))
            self.assertAlmostEqual(r3["value"], r2["value"] * (1 - (IC.FEE_EQ_SELL + IC.SLIP_EQ + IC.FEE_FI)), delta=1)


class Selection(unittest.TestCase):
    def test_top_by_value_with_isin(self):
        vals = {f["ins"]: v for f, v in zip(FI, [5, 9, 7, 1, 8, 6])}

        def get(url, timeout=20, tries=2):
            ins = url.rstrip("/").split("/")[-2] if "DailyList" in url else url.rstrip("/").split("/")[-1]
            if "GetInstrumentInfo" in url:
                return {"instrumentInfo": {"instrumentID": "IRT_" + ins}}
            return {"closingPriceDaily": [{"dEven": 20260101 + i, "pClosing": 10, "priceYesterday": 10, "zTotTran": 3,
                                           "qTotCap": vals[ins] * 1e12} for i in range(70)]}
        fi = [dict(f, isin="") for f in FI]
        with Box(STOCKS, 0):
            (IC.FUNDS_FILE).write_text(json.dumps({"funds": fi}, ensure_ascii=False), encoding="utf-8")
            st = IC.refresh_selection(IC.config(), get)
        self.assertEqual([f["sym"] for f in st["selected"]], ["یاقوت", "آوند", "کارا", "سپر", "پاسارگاد"])
        self.assertTrue(all(f["isin"].startswith("IRT_") for f in st["selected"]))


class RunIntegration(unittest.TestCase):
    """fund_orders.run(): War2 first, sleeve sells after War2 sells, sleeve buys last; nothing real is touched."""

    def _run(self, box, cash, dry=False):
        import types
        sent = []
        oc = types.ModuleType("order_candidates")
        oc._free_balance = lambda: cash
        oc._open_orders = lambda: []
        oc.execute = lambda plan, dry=False: {"orders": [{"submitted": True, "message": "ok", "orderid": "1"}]}

        def flow(symbol, isin, qty, price, side, dry_):
            sent.append((side, symbol, isin, qty, dry_))
            return {"submitted": not dry_, "message": "ok", "placed_orderid": "7", "qty": qty}
        with mock.patch.dict(sys.modules, {"order_candidates": oc, "trade_journal": None, "pw_lock": None,
                                           "cancel_orders": None, "market_cal": None}), \
                mock.patch.object(FO, "_flow", flow), mock.patch.object(FO, "_halt_state", lambda s: {"halted": False}), \
                mock.patch.object(FO, "_buy_px", lambda s, r: (1000, "t")), \
                mock.patch.object(FO, "_sell_px", lambda s, r, floor_share=0.0: (1000, "t")), \
                mock.patch.object(FO, "_ref_close", lambda s, plan: 1000.0), \
                mock.patch.object(IC, "buy_px", lambda f, get=None: (10000, "t")), \
                mock.patch.object(IC, "sell_px", lambda f, get=None: (9990, "t")), \
                mock.patch.object(FO, "time") as t:
            t.time.return_value = 0
            t.sleep = lambda s: None
            rep = FO.run(dry=dry, force=True)
        return rep, sent

    def test_live_buy_records_ownership_once_a_day(self):
        with Box(STOCKS, 1_350_000_000, idle_cfg=IDLE, istate=SEL) as b:
            rep, sent = self._run(b, 1_350_000_000)
            self.assertEqual([x[1] for x in sent], [f["sym"] for f in FI[:5]])
            self.assertTrue(all(x[0] == "buy" and x[2].startswith("IRT3") and not x[4] for x in sent))
            own = IC.load_state()["owned"]
            self.assertEqual(sorted(own), sorted(f["sym"] for f in FI[:5]))
            rep2, sent2 = self._run(b, 1_350_000_000)            # same day: no second sleeve buy
            self.assertEqual(sent2, [])
            ev = [json.loads(l) for l in (FO.OLOG).read_text(encoding="utf-8").splitlines()]
            self.assertTrue(any(e["event"] == "idle_cash_plan" for e in ev))
            self.assertNotIn("idle_cash_buy", (FO.ORDERS_LOG.read_text(encoding="utf-8")
                                               if FO.ORDERS_LOG.exists() else ""))

    def test_disabled_logs_but_never_buys(self):
        with Box(STOCKS, 1_350_000_000, idle_cfg={"enabled": False}, istate=SEL) as b:
            rep, sent = self._run(b, 1_350_000_000)
        self.assertEqual(sent, [])
        self.assertEqual(rep["idle_cash"]["phase"], "buy")

    def test_dry_run_sends_dry_flow(self):
        with Box(STOCKS, 1_350_000_000, idle_cfg=IDLE, istate=SEL) as b:
            rep, sent = self._run(b, 1_350_000_000, dry=True)
            self.assertTrue(sent and all(x[4] for x in sent))
            self.assertFalse(IC.load_state().get("owned"))

    def test_sells_before_rebalance_even_when_disabled(self):
        own = {f["sym"]: {"qty": 27000, "last_buy_day": "2026-12-01"} for f in FI[:5]}
        pos = dict(STOCKS, **{f["sym"]: (27_000, 10_000.0) for f in FI[:5]})
        plan = {"at": NOW, "action": "hold", "session": 1, "sessions_since_rebalance": 19}
        with Box(pos, 0, idle_cfg={"enabled": False}, istate=dict(SEL, owned=own), plan=plan) as b:
            rep, sent = self._run(b, 0)
            self.assertEqual([(x[0], x[1], x[3]) for x in sent], [("sell", f["sym"], 27000) for f in sorted(FI[:5], key=lambda f: f["sym"])])
            self.assertFalse(IC.load_state().get("owned"))

    def test_war2_sandbox_never_touches_sleeve_state(self):
        with Box(STOCKS, 1_350_000_000, idle_cfg=IDLE, istate=SEL) as b:
            with mock.patch.object(IC, "STATE", Path(tempfile.mkdtemp())):
                rep, sent = self._run(b, 1_350_000_000)
        self.assertEqual(sent, [])
        self.assertIsNone(rep.get("idle_cash"))


if __name__ == "__main__":
    unittest.main()
