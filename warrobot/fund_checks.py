"""Read-only F3/War2 view for the readiness checks (Hark, 2026-11-28).

Used by rehearse_morning.py (08:27), ready_check.py (08:30/08:38/08:45), preopen_ready.py (08:33),
preflight.py (08:36) and readiness_check.py (21:55). Until 2026-11-28 those checks read the V3 list
state/candidates.csv; in fund mode (config.json strategy.version == "fund" and strategy.fund.enabled)
they now read the F3/War2 plan instead:

  * target names + reference closes : state/fund_plan.json (written by fund_live.py --plan at 21:30)
  * the orders the bot would send    : fund_orders.py --plan-only --force (no browser, no order, no log)

Nothing here sends, cancels or logs an order, and nothing writes to state/. V3 mode is unchanged.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
for _p in (BASE, BASE / "src", BASE.parent / "Tse2" / "orderflow", BASE.parent / "TeseRobot" / "src",
           BASE.parent / "TeseRobot"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

STATE = BASE / "state"
PLAN = STATE / "fund_plan.json"
CONFIG = BASE / "config.json"
AFRAN = "افران"
AFRAN_ISIN = "IRT1AFRN0001"
MANUAL_ONLY = {"افران", "خساپا"}
PLAN_MAX_AGE_H = 4 * 24          # = fund_orders.PLAN_MAX_AGE_DAYS


def _cfg() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def fund_cfg() -> dict:
    return ((_cfg().get("strategy") or {}).get("fund") or {})


def fund_mode() -> bool:
    s = _cfg().get("strategy") or {}
    return str(s.get("version") or "") == "fund" and bool((s.get("fund") or {}).get("enabled"))


def label() -> str:
    fc = fund_cfg()
    return str(fc.get("name") or fc.get("variant") or "F3")


def load_plan() -> dict:
    try:
        return json.loads(PLAN.read_text(encoding="utf-8"))
    except Exception:
        return {}


def plan_age_hours(plan: dict) -> float | None:
    """fund_plan.json "at" is the server's local (Pacific) clock, like datetime.now() here."""
    try:
        return (datetime.now() - datetime.strptime(str(plan.get("at")), "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600
    except Exception:
        return None


def resolve_isin(symbol: str) -> str:
    if symbol == AFRAN:
        return AFRAN_ISIN
    try:
        import tsetmc as api
        return str((api.resolve(symbol) or {}).get("isin") or "")
    except Exception:
        return ""


def targets(plan: dict | None = None) -> list[dict]:
    """The plan's target names in rank order with their reference close (rows look like candidates.csv:
    symbol / close / isin; isin is filled by resolve_isin when asked)."""
    plan = load_plan() if plan is None else plan
    closes = {}
    for r in plan.get("ranked_top") or []:
        if r.get("sym"):
            closes[str(r["sym"])] = float(r.get("close") or 0)
    for b in plan.get("buys") or []:
        if b.get("symbol") and float(b.get("ref_price") or 0) > 0:
            closes[str(b["symbol"])] = float(b["ref_price"])
    names = [str(s) for s in (plan.get("target") or [])] or [str(b.get("symbol")) for b in plan.get("buys") or []]
    if not names:
        # a "hold" plan (no rebalance session) carries no target: fund_orders.current_target() then buys the
        # committed target of state/fund_state.json -> the checks must read the same list (Hark fix 2026-11-28 22:50)
        try:
            st = json.loads((STATE / "fund_state.json").read_text(encoding="utf-8"))
            names = [str(s) for s in (st.get("target") or [])]
        except Exception:
            names = []
    rows = [{"symbol": s, "close": closes.get(s, 0.0), "isin": "", "rank": i}
            for i, s in enumerate(names, 1) if s and s not in MANUAL_ONLY]
    for r in rows:
        # a committed target name that left ranked_top has no close in the plan: use the same fallback as
        # fund_orders._ref_close (price_discovery.last_trade -> yesterday / close)  (Hark fix 2026-11-28)
        if not r["close"]:
            try:
                import price_discovery as pdsc
                lt = pdsc.last_trade(r["symbol"]) or {}
                r["close"] = float(lt.get("yesterday") or lt.get("close") or 0)
            except Exception:
                pass
    return rows


def plan_summary(plan: dict | None = None) -> dict:
    plan = load_plan() if plan is None else plan
    age = plan_age_hours(plan)
    t = targets(plan)
    problems = []
    if not plan:
        problems.append("فایل state/fund_plan.json وجود ندارد یا خوانا نیست (برنامهٔ شبانهٔ ۲۱:۳۰ اجرا نشده)")
    elif age is None or age > PLAN_MAX_AGE_H:
        problems.append(f"برنامهٔ F3 کهنه است (at={plan.get('at')})")
    if plan and not t:
        problems.append("برنامهٔ F3 هیچ نماد هدفی ندارد")
    if (plan.get("notes") or []):
        problems += [f"یادداشت برنامه: {str(n)[:80]}" for n in plan["notes"][:3] if "error" in str(n).lower()]
    if plan.get("rahavard_stale"):
        problems.append(f"دادهٔ بنیادی رهاورد کهنه: {plan.get('rahavard_stale')}")
    return {"ok": not problems, "at": plan.get("at"), "age_h": None if age is None else round(age, 1),
            "action": plan.get("action"), "session": plan.get("session"), "n_targets": len(t),
            "targets": [x["symbol"] for x in t], "problems": problems}


def planned_orders(timeout: int = 600) -> dict:
    """fund_orders.py --plan-only --force in a child process: the stop / افران / rebalance sells and the buys the
    bot would place right now from the last cash snapshot (افران sale simulated). No browser, no order."""
    env = dict(os.environ, FLOW_DRY="1")
    try:
        p = subprocess.run([sys.executable, str(BASE / "fund_orders.py"), "--plan-only", "--force"], cwd=str(BASE),
                           capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
                           env=env)
        text = p.stdout or ""
        rep = {}
        lines = text.splitlines(keepends=True)
        for i, ln in enumerate(lines):
            if ln.startswith("{"):
                try:
                    rep = json.loads("".join(lines[i:]))
                    break
                except Exception:
                    continue
        plan = rep.get("plan") or {}
        return {"ok": p.returncode == 0 and bool(plan), "rc": p.returncode, "plan": plan,
                "err": "" if plan else ((p.stderr or "") + text)[-300:]}
    except Exception as exc:
        return {"ok": False, "rc": 1, "plan": {}, "err": str(exc)[:200]}


def sells_of(plan: dict) -> list[dict]:
    """Planned sells in the order fund_orders sends them: War2 stops, افران excess, rebalance sells."""
    return list(plan.get("stop_sells") or []) + ([plan["afran_sell"]] if plan.get("afran_sell") else []) + \
        list(plan.get("sells") or [])


def orders_summary(plan: dict) -> str:
    cap = plan.get("capital") or {}
    s = sells_of(plan)
    b = plan.get("buys") or []
    return (f"cash={float(cap.get('cash') or 0):,.0f} per_name={float(plan.get('per_name') or 0):,.0f} "
            f"sells={[(x.get('symbol'), x.get('qty')) for x in s]} buys={[(x.get('symbol'), x.get('qty')) for x in b]}"
            + (f" waiting={plan.get('waiting_for_cash')}" if plan.get("waiting_for_cash") else ""))
