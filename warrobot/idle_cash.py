"""War2 idle-cash sleeve + paper shadow (Hark, owner-approved 2026-12-16 23:14 Tehran).

War2 itself is unchanged.  Cash that War2 will not spend before its next rebalance (stop-loss sale money,
unused cash, the money of a manual افران sale - owner decision 2026-12-16) is parked in the most liquid
fixed-income ETFs and sold again shortly before the rebalance.

config.json  strategy.idle_cash   (every key optional; missing section = OFF)
  enabled              false    master switch; false = the decision is still computed and logged, no order
  n_funds              5        how many fixed-income ETFs (equal parts)
  funds                "auto"   "auto" = top n_funds of idle_cash_funds.json by 60-session traded value,
                                refreshed from TSETMC on every rebalance night; or a list of symbols
  min_amount_rial      100e6    park only when the idle cash (after the buffer) is at least this
  min_order_rial       20e6     no single fund order below this
  buffer_rial          20e6     always left in cash (fees / rounding) ...
  buffer_pct           0.01     ... plus this share of the cash
  min_sessions_left    3        buy only when the next rebalance is MORE than this many sessions away
  sell_before_sessions 2        sell everything when the next rebalance is this many sessions away or closer
  snapshot_max_age_min 30       a broker positions snapshot older than this (or empty) blocks every buy
  shadow               true     paper-only shadow of the «هم وزن when the index > its 50-session average,
                                else fixed income» rule (state/idle_shadow.csv), never an order

Sessions: tonight's 21:30 plan carries sessions_since_rebalance = k.  The morning after is session k+1 of the
cycle; the rebalance plan is built on the night k = rebalance_sessions (21) and its orders go out the morning
after, so a morning has  left = rebalance_sessions - k  sessions before the rebalance morning.

Decision per fund_orders run (decide()):
  SELL ALL of the sleeve when the run executes a new rebalance, or left <= sell_before_sessions.
  SELL PART when War2 itself waits for cash this run (waiting_for_cash / top-ups): enough to cover the need.
  BUY only when War2 is quiet this run (no stop / afran / rebalance sell, no buy, nobody waiting for cash),
      left > min_sessions_left, the positions snapshot is fresh and non-empty, no sleeve sell/buy today:
      idle = cash x 0.995 - cash kept for halted War2 names - buffer; split equally over the selected funds
      (halted funds skipped, their part stays cash).
Sleeve units are never War2 positions: fund_ledger excludes universe_symbols() from the War2 holdings
(stop / rank / rebalance / afran logic never see them) and counts their value as cash in the total, so War2's
per-name budget and the afran target are exactly what they would be with the money in cash.
Ownership: state/idle_cash_state.json "owned" = units the sleeve bought (submitted qty), clipped to the broker
qty on a later day; only owned units are ever sold.  افران / خساپا are never in the sleeve.

Files: idle_cash_funds.json (candidates), state/idle_cash_state.json, state/idle_cash.jsonl (log),
       state/idle_shadow_state.json + state/idle_shadow.csv (shadow).
CLI:   python idle_cash.py --status | --refresh | --shadow | --nightly
"""
from __future__ import annotations

import csv
import json
import math
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE = Path(__file__).resolve().parent
STATE = BASE / "state"
FUNDS_FILE = BASE / "idle_cash_funds.json"
ISTATE = STATE / "idle_cash_state.json"
ILOG = STATE / "idle_cash.jsonl"
SH_STATE = STATE / "idle_shadow_state.json"
SH_CSV = STATE / "idle_shadow.csv"
API = "https://cdn.tsetmc.com/api"
HDR = {"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Referer": "https://tsetmc.com/"}
INDEX_INS = "32097828799138957"                      # TSETMC total index (شاخص کل)
EQUITY_FUND = {"sym": "هم وزن", "ins": "47041908051542008"}   # صندوق شاخصی کیان (هم وزن), research rule B
NEVER = {"افران", "خساپا"}
REASON_BUY, REASON_SELL = "idle_cash_buy", "idle_cash_sell"
FEE_FI = 0.00036875                                    # fixed-income ETF fee per side
FEE_FI_SIZE = 0.0005                                   # sizing margin for a fund buy
FEE_EQ_BUY, FEE_EQ_SELL, SLIP_EQ = 0.002245, 0.0023, 0.001
SPEND_SHARE = 0.995
DEFAULTS = {"enabled": False, "n_funds": 5, "funds": "auto", "min_amount_rial": 100e6, "min_order_rial": 20e6,
            "buffer_rial": 20e6, "buffer_pct": 0.01, "min_sessions_left": 3, "sell_before_sessions": 2,
            "snapshot_max_age_min": 30, "shadow": True, "lookback_sessions": 60}


def norm(s) -> str:
    return str(s or "").replace("ي", "ی").replace("ك", "ک").strip()


def tehran_now() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Tehran")).replace(tzinfo=None)
    except Exception:
        from datetime import timezone
        return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=3, minutes=30)


def _read(p: Path, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8-sig"))
    except Exception:
        return {} if default is None else default


def _write(p: Path, d) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(p) + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(p)


def log(event: str, **kw) -> dict:
    rec = {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "at_tehran": tehran_now().strftime("%Y-%m-%d %H:%M:%S"), "event": event, **kw}
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        with ILOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass
    return rec


def config(path=None) -> dict:
    try:
        raw = json.loads(Path(path or BASE / "config.json").read_text(encoding="utf-8-sig"))
        sec = ((raw.get("strategy") or {}).get("idle_cash")) or {}
    except Exception:
        sec = {}
    out = dict(DEFAULTS)
    out.update({k: v for k, v in sec.items() if k in DEFAULTS and v is not None})
    out["enabled"] = bool(out["enabled"])
    out["shadow"] = bool(out["shadow"])
    for k in ("n_funds", "min_sessions_left", "sell_before_sessions", "lookback_sessions"):
        try:
            out[k] = max(0, int(out[k]))
        except Exception:
            out[k] = DEFAULTS[k]
    out["n_funds"] = max(1, min(10, out["n_funds"]))
    for k in ("min_amount_rial", "min_order_rial", "buffer_rial", "buffer_pct", "snapshot_max_age_min"):
        try:
            out[k] = max(0.0, float(out[k]))
        except Exception:
            out[k] = DEFAULTS[k]
    return out


# ------------------------------------------------------------------ state / universe
def load_state() -> dict:
    d = _read(ISTATE)
    return d if isinstance(d, dict) else {}


def save_state(st: dict) -> None:
    _write(ISTATE, st)


def candidates() -> list[dict]:
    d = _read(FUNDS_FILE)
    out = []
    for f in (d.get("funds") or []):
        s = norm(f.get("sym"))
        if s and s not in NEVER and f.get("ins"):
            out.append({"sym": s, "ins": str(f["ins"]), "isin": f.get("isin") or "", "name": f.get("name") or ""})
    return out


def universe_symbols() -> set:
    """every symbol the sleeve may hold: candidates + selected + owned (never افران / خساپا).
    fund_ledger removes these from the War2 holdings and counts their value as cash."""
    st = load_state()
    syms = {f["sym"] for f in candidates()}
    syms |= {norm(f.get("sym")) for f in (st.get("selected") or [])}
    syms |= {norm(s) for s in (st.get("owned") or {})}
    try:
        cfg = config()
        if isinstance(cfg.get("funds"), list):
            syms |= {norm(s) for s in cfg["funds"]}
    except Exception:
        pass
    return {s for s in syms if s and s not in NEVER}


# ------------------------------------------------------------------ TSETMC (read only)
def _get(url: str, timeout: int = 20, tries: int = 2):
    last = ""
    for a in range(tries):
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=HDR), timeout=timeout).read())
        except Exception as e:
            last = str(e)[:100]
            time.sleep(1 + a)
    raise RuntimeError(last)


def daily(ins: str, n: int = 80, get=None) -> list:
    """[[dEven, pClosing, priceYesterday, zTotTran, qTotCap, pDrCotVal], ...] oldest first."""
    d = (get or _get)(f"{API}/ClosingPrice/GetClosingPriceDailyList/{ins}/{n}") or {}
    rows = []
    for r in d.get("closingPriceDaily") or []:
        try:
            rows.append([int(r["dEven"]), float(r.get("pClosing") or 0), float(r.get("priceYesterday") or 0),
                         float(r.get("zTotTran") or 0), float(r.get("qTotCap") or 0), float(r.get("pDrCotVal") or 0)])
        except Exception:
            pass
    return sorted(rows)


def index_history(get=None) -> list:
    """[[dEven, close], ...] oldest first (TSETMC total index)."""
    d = (get or _get)(f"{API}/Index/GetIndexB2History/{INDEX_INS}", timeout=30) or {}
    rows = []
    for r in d.get("indexB2") or []:
        try:
            rows.append([int(r["dEven"]), float(r["xNivInuClMresIbs"])])
        except Exception:
            pass
    return sorted(rows)


def instrument(ins: str, get=None) -> dict:
    return ((get or _get)(f"{API}/Instrument/GetInstrumentInfo/{ins}") or {}).get("instrumentInfo") or {}


def market(ins: str, get=None) -> dict:
    """{floor, ceiling, bid, ask, ref} for an ETF by insCode (official band + best limits)."""
    get = get or _get
    out = {"floor": 0, "ceiling": 0, "bid": 0, "ask": 0, "ref": 0}
    try:
        info = instrument(ins, get)
        st = info.get("staticThreshold") or {}
        out["floor"] = int(float(st.get("psGelStaMin") or 0))
        out["ceiling"] = int(float(st.get("psGelStaMax") or 0))
    except Exception:
        pass
    try:
        book = (get(f"{API}/BestLimits/{ins}") or {}).get("bestLimits") or []
        if book:
            out["bid"] = int(float(book[0].get("pMeDem") or 0))
            out["ask"] = int(float(book[0].get("pMeOf") or 0))
    except Exception:
        pass
    try:
        ci = (get(f"{API}/ClosingPrice/GetClosingPriceInfo/{ins}") or {}).get("closingPriceInfo") or {}
        out["ref"] = float(ci.get("pClosing") or ci.get("priceYesterday") or 0)
    except Exception:
        pass
    return out


def _clamp(p: float, lo: int, hi: int) -> int:
    p = int(round(p))
    if lo and p < lo:
        p = lo
    if hi and p > hi:
        p = hi
    return p


def buy_px(f: dict, get=None) -> tuple[int, str]:
    m = market(f["ins"], get)
    if m["ask"]:
        return _clamp(m["ask"], m["floor"], m["ceiling"]), "best_ask"
    if m["ref"]:
        return _clamp(m["ref"] * 1.002, m["floor"], m["ceiling"]), "ref+0.2%"
    return 0, "none"


def sell_px(f: dict, get=None) -> tuple[int, str]:
    m = market(f["ins"], get)
    ref = m["ref"] or m["bid"]
    px, src = (m["bid"], "best_bid") if m["bid"] else ((int(round(ref * 0.998)), "ref-0.2%") if ref else (0, "none"))
    if ref and px < ref * 0.995:                      # never dump a fixed-income fund below 99.5 % of its close
        px, src = int(math.ceil(ref * 0.995)), src + "+min_0.995"
    return _clamp(px, m["floor"], m["ceiling"]) if px else 0, src


# ------------------------------------------------------------------ selection (rebalance nights)
def refresh_selection(cfg: dict | None = None, get=None, deadline_s: float = 180.0, force: bool = False) -> dict:
    """top n_funds candidates by average traded value over the last lookback sessions (TSETMC).
    Needs a trade on >= 90 % of those sessions and on the newest market session."""
    cfg = cfg or config()
    st = load_state()
    cands = candidates()
    if isinstance(cfg.get("funds"), list):
        want = [norm(s) for s in cfg["funds"]]
        by = {f["sym"]: f for f in cands}
        cands = [by[s] for s in want if s in by]
    t0, rows = time.time(), []
    for f in cands:
        if time.time() - t0 > deadline_s:
            break
        try:
            h = daily(f["ins"], cfg["lookback_sessions"] + 10, get)
        except Exception:
            continue
        rows.append((f, h))
    newest = max((h[-1][0] for _, h in rows if h), default=0)
    scored = []
    lb = cfg["lookback_sessions"]
    for f, h in rows:
        last = [r for r in h if r[3] > 0][-lb:]
        if not last or last[-1][0] != newest or len(last) < 0.9 * lb:
            continue
        scored.append(dict(f, val=round(sum(r[4] for r in last) / lb, 0), close=last[-1][1], last_session=last[-1][0]))
    scored.sort(key=lambda x: -x["val"])
    sel = scored[:cfg["n_funds"]]
    if len(sel) < cfg["n_funds"] and st.get("selected") and not force:
        log("selection_kept", reason=f"only {len(sel)} funds scored", scored=len(scored))
        return st
    for f in sel:
        if not f.get("isin"):
            try:
                f["isin"] = str(instrument(f["ins"], get).get("instrumentID") or "")
            except Exception:
                f["isin"] = ""
    sel = [f for f in sel if f.get("isin")]
    if not sel:
        log("selection_failed", scored=len(scored))
        return st
    st["selected"] = [{k: f.get(k) for k in ("sym", "ins", "isin", "name", "val", "close", "last_session")} for f in sel]
    st["selected_at_tehran"] = tehran_now().strftime("%Y-%m-%d %H:%M")
    st["selected_session"] = newest
    save_state(st)
    log("selection", funds=[(f["sym"], f["val"]) for f in sel], newest=newest, scored=len(scored))
    return st


def selected(st: dict | None = None) -> list[dict]:
    st = st if st is not None else load_state()
    return [dict(f, sym=norm(f.get("sym"))) for f in (st.get("selected") or []) if f.get("isin") and f.get("ins")]


# ------------------------------------------------------------------ ownership
def owned(st: dict, snap: dict, today: str) -> dict:
    """{symbol: qty the sleeve owns now} = recorded qty, clipped to the broker qty once its buy day is over."""
    out = {}
    for s, v in (st.get("owned") or {}).items():
        s = norm(s)
        q = float((v or {}).get("qty") or 0)
        held = float((snap.get(s) or {}).get("qty") or 0) if snap else None
        if held is not None and str((v or {}).get("last_buy_day") or "") < today:
            q = min(q, held)                       # unfilled / expired buys disappear, partial fills shrink
        if q > 0:
            out[s] = q
    return out


def record_order(sym: str, side: str, qty: float, submitted: bool, today: str) -> None:
    if not submitted or qty <= 0:
        return
    st = load_state()
    ow = st.setdefault("owned", {})
    v = ow.get(sym) or {"qty": 0}
    if side == "buy":
        v["qty"] = float(v.get("qty") or 0) + qty
        v["last_buy_day"] = today
    else:
        v["qty"] = max(0.0, float(v.get("qty") or 0) - qty)
        v["last_sell_day"] = today
    if v["qty"] <= 0:
        ow.pop(sym, None)
    else:
        ow[sym] = v
    save_state(st)


def sync_owned(snap: dict, today: str) -> dict:
    """persist the clipped ownership (only with a broker snapshot)."""
    st = load_state()
    if not snap:
        return st
    cur = owned(st, snap, today)
    ow = st.get("owned") or {}
    for s in list(ow):
        if norm(s) not in cur:
            ow.pop(s, None)
        else:
            ow[s]["qty"] = cur[norm(s)]
    st["owned"] = ow
    save_state(st)
    return st


# ------------------------------------------------------------------ the decision (no orders)
def sessions_left(plan: dict, rebalance_sessions: int, new_rebalance: bool) -> int | None:
    if new_rebalance or plan.get("action") == "rebalance":
        return 0
    k = plan.get("sessions_since_rebalance")
    if k is None:
        return None
    try:
        return int(rebalance_sessions) - int(k)
    except Exception:
        return None


def snapshot_age_min(at: str) -> float | None:
    try:
        return (datetime.now() - datetime.strptime(str(at)[:19], "%Y-%m-%d %H:%M:%S")).total_seconds() / 60.0
    except Exception:
        return None


def decide(p: dict, cash: float, plan: dict, snap_at: str, snap: dict, open_orders: list, today: str,
           activity_today: dict, plan_fresh: bool, rebalance_sessions: int = 21, cfg: dict | None = None,
           st: dict | None = None, buy_px_fn=None, sell_px_fn=None, halted_fn=None) -> dict:
    """p = fund_orders.plan_now() of this run (War2).  Returns {"phase", "sells", "buys", "notes", ...}."""
    cfg = cfg or config()
    st = st if st is not None else load_state()
    buy_px_fn = buy_px_fn or buy_px
    sell_px_fn = sell_px_fn or sell_px
    out = {"enabled": cfg["enabled"], "phase": "idle", "sells": [], "buys": [], "notes": []}
    sel = selected(st)
    by_sym = {f["sym"]: f for f in sel}
    for f in candidates():
        by_sym.setdefault(f["sym"], f)
    own = owned(st, snap, today) if snap else {norm(s): float((v or {}).get("qty") or 0)
                                                 for s, v in (st.get("owned") or {}).items()}
    out["owned"] = own
    out["owned_value"] = round(sum(q * float((snap.get(s) or {}).get("price") or 0) for s, q in own.items()), 0)
    open_syms = {norm(o.get("symbol")) for o in (open_orders or [])}
    new_reb = bool(p.get("new_rebalance"))
    left = sessions_left(plan, rebalance_sessions, new_reb) if (plan_fresh or new_reb) else None
    out["sessions_left"] = left
    age = snapshot_age_min(snap_at)
    out["snapshot_age_min"] = None if age is None else round(age, 1)

    def sell(sym: str, qty: float, why: str):
        f = by_sym.get(sym) or {}
        if not f.get("ins"):
            out["notes"].append(f"{sym}: no TSETMC code, cannot price the sale"); return 0.0
        if sym in open_syms:
            out["notes"].append(f"{sym}: an order is already open"); return 0.0
        if sym in activity_today.get("sell", set()):
            out["notes"].append(f"{sym}: sleeve sale already sent today"); return 0.0
        px, src = sell_px_fn(f)
        q = int(qty)
        if px <= 0 or q <= 0:
            out["notes"].append(f"{sym}: no sell price"); return 0.0
        out["sells"].append({"side": "sell", "symbol": sym, "isin": f.get("isin") or "", "qty": q, "price": px,
                             "price_source": src, "reason": REASON_SELL, "why": why, "value": round(q * px, 0)})
        return q * px

    # ---- 1) sell everything before the rebalance
    if own and (new_reb or (left is not None and left <= cfg["sell_before_sessions"])):
        out["phase"] = "sell_before_rebalance"
        for s, q in sorted(own.items()):
            sell(s, q, "rebalance" if new_reb else f"{left} sessions to the rebalance")
        return out
    # ---- 2) War2 needs cash now -> sell enough of the sleeve
    need = 0.0
    waiting = list(p.get("waiting_for_cash") or [])
    if waiting:
        per = float(p.get("per_name") or 0)
        held = (p.get("capital") or {}).get("fund") or {}
        for s in waiting:
            need += max(0.0, per - float(held.get(s) or 0))
        need = max(0.0, need - max(0.0, float(p.get("spendable") or 0)))
    if own and need > 0:
        out["phase"] = "sell_for_war2"
        out["war2_need"] = round(need, 0)
        rows = sorted(own.items(), key=lambda kv: -kv[1] * float((snap.get(kv[0]) or {}).get("price") or 0))
        got = 0.0
        for s, q in rows:
            if got >= need:
                break
            px = float((snap.get(s) or {}).get("price") or 0)
            qq = q if px <= 0 else min(q, math.ceil((need - got) * 1.01 / px))
            got += sell(s, qq, "War2 waits for cash: " + ", ".join(waiting[:4]))
        return out
    # ---- 3) buy with the idle cash
    out["phase"] = "check_buy"
    war2_busy = (p.get("stop_sells") or p.get("sells") or p.get("afran_sell") or p.get("buys") or waiting)
    if war2_busy:
        out["notes"].append("War2 trades / waits this run: no sleeve buy"); return out
    if left is None:
        out["notes"].append("no fresh plan / sessions to the rebalance unknown: no sleeve buy"); return out
    if left <= cfg["min_sessions_left"]:
        out["notes"].append(f"rebalance in {left} sessions (<= {cfg['min_sessions_left']}): no sleeve buy"); return out
    if not snap or age is None or age > cfg["snapshot_max_age_min"] or age < -5:
        out["notes"].append("no fresh broker positions snapshot: no sleeve buy"); return out
    if not (p.get("capital") or {}).get("fund_value"):
        out["notes"].append("War2 holdings not visible in the snapshot: no sleeve buy"); return out
    if activity_today.get("buy") or activity_today.get("sell"):
        out["notes"].append("sleeve already traded today: no second buy"); return out
    if not sel:
        out["notes"].append("no fund selection yet (python idle_cash.py --refresh)"); return out
    kept = sum(float(x.get("cash_kept") or 0) for x in (p.get("skipped_halted") or []))
    buffer = cfg["buffer_rial"] + cfg["buffer_pct"] * max(0.0, cash)
    idle = max(0.0, cash) * SPEND_SHARE - kept - buffer
    out.update(idle=round(idle, 0), halted_cash_kept=round(kept, 0), buffer=round(buffer, 0))
    if idle < cfg["min_amount_rial"]:
        out["notes"].append(f"idle cash {idle:,.0f} < minimum {cfg['min_amount_rial']:,.0f}"); return out
    part = idle / len(sel)
    if part < cfg["min_order_rial"]:
        out["notes"].append(f"part per fund {part:,.0f} < min order"); return out
    out["phase"] = "buy"
    halted_fn = halted_fn or (lambda s: {})
    for f in sel:
        s = f["sym"]
        if s in open_syms:
            out["notes"].append(f"{s}: an order is already open"); continue
        hs = halted_fn(s) or {}
        if hs.get("halted"):
            out["notes"].append(f"{s}: halted ({hs.get('code')}), its part stays cash"); continue
        px, src = buy_px_fn(f)
        if px <= 0:
            out["notes"].append(f"{s}: no buy price"); continue
        qty = int(part / (px * (1 + FEE_FI_SIZE)))
        if qty <= 0 or qty * px < cfg["min_order_rial"] * 0.9:
            continue
        out["buys"].append({"side": "buy", "symbol": s, "isin": f["isin"], "qty": qty, "price": px,
                            "price_source": src, "reason": REASON_BUY, "budget": round(part, 0),
                            "order_value": round(qty * px * (1 + FEE_FI), 0)})
    return out


# ------------------------------------------------------------------ shadow (paper only)
def _ret(rows_by: dict, d: int) -> float:
    r = rows_by.get(d)
    if not r or r[3] <= 0 or r[2] <= 0 or r[1] <= 0:
        return 0.0
    g = r[1] / r[2] - 1
    return g if -0.5 < g < 0.5 else 0.0


def shadow_update(get=None, st_sel: list | None = None, notional: float = 1e9) -> dict:
    """advance the paper shadow to the newest TSETMC session; one csv row per new session."""
    idx = index_history(get)
    if len(idx) < 60:
        raise RuntimeError("index history too short")
    sessions = [d for d, _ in idx]
    closes = {d: c for d, c in idx}
    sh = _read(SH_STATE)
    last = int(sh.get("last_session") or 0)
    newest = sessions[-1]
    if last and newest <= last:
        return {"ok": True, "unchanged": True, "last_session": last, "value": sh.get("value")}
    eq = {r[0]: r for r in daily(EQUITY_FUND["ins"], 120, get)}
    fis = st_sel if st_sel is not None else selected()
    fi_rows = {}
    for f in fis:
        try:
            fi_rows[f["sym"]] = {r[0]: r for r in daily(f["ins"], 120, get)}
        except Exception:
            pass

    def ma50(d):
        i = sessions.index(d)
        w = [closes[x] for x in sessions[max(0, i - 49): i + 1]]
        return sum(w) / len(w) if len(w) == 50 else None

    def fi_ret(d):
        rr = [_ret(v, d) for v in fi_rows.values() if d in v]
        return sum(rr) / len(rr) if rr else 0.0

    new_rows = []
    if not last:                     # start: paper money enters tonight at the close, per tonight's signal
        m = ma50(newest)
        sig = "equity" if (m and closes[newest] > m) else "fixed_income"
        v0 = notional * (1 - (FEE_EQ_BUY + SLIP_EQ if sig == "equity" else FEE_FI))
        sh = {"start_session": newest, "notional": notional, "holding": sig, "pending": sig, "value": v0,
              "fi_only": notional * (1 - FEE_FI), "switches": 0, "last_session": newest,
              "equity_fund": EQUITY_FUND["sym"], "fi_funds": [f["sym"] for f in fis]}
        new_rows.append({"session": newest, "index": closes[newest], "ma50": round(m or 0, 1), "signal": sig,
                         "holding": sig, "ret": 0.0, "shadow_value": round(v0, 0),
                         "fi_only_value": round(sh["fi_only"], 0), "switch": "start"})
    else:
        for d in [x for x in sessions if x > last]:
            hold = sh.get("holding") or "fixed_income"
            r = _ret(eq, d) if hold == "equity" else fi_ret(d)
            v = float(sh["value"]) * (1 + r)
            fo = float(sh["fi_only"]) * (1 + fi_ret(d))
            sw = ""
            pend = sh.get("pending") or hold
            if pend != hold:         # yesterday's signal is executed at today's close
                cost = (FEE_EQ_SELL + SLIP_EQ + FEE_FI) if hold == "equity" else (FEE_FI + FEE_EQ_BUY + SLIP_EQ)
                v *= 1 - cost
                sw = f"{hold}->{pend}"
                hold = pend
                sh["switches"] = int(sh.get("switches") or 0) + 1
            m = ma50(d)
            sig = "equity" if (m and closes[d] > m) else "fixed_income"
            sh.update(holding=hold, pending=sig, value=v, fi_only=fo, last_session=d)
            new_rows.append({"session": d, "index": closes[d], "ma50": round(m or 0, 1), "signal": sig,
                             "holding": hold, "ret": round(r, 6), "shadow_value": round(v, 0),
                             "fi_only_value": round(fo, 0), "switch": sw})
    sh["updated_tehran"] = tehran_now().strftime("%Y-%m-%d %H:%M")
    sh["fi_funds"] = [f["sym"] for f in fis]
    _write(SH_STATE, sh)
    new_file = not SH_CSV.exists()
    with SH_CSV.open("a", encoding="utf-8-sig" if new_file else "utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["session", "index", "ma50", "signal", "holding", "ret", "shadow_value",
                                           "fi_only_value", "switch"])
        if new_file:
            w.writeheader()
        for r in new_rows:
            w.writerow(r)
    log("shadow", rows=len(new_rows), last_session=sh["last_session"], holding=sh["holding"],
        pending=sh["pending"], value=round(sh["value"], 0), fi_only=round(sh["fi_only"], 0))
    return {"ok": True, "rows": len(new_rows), **{k: sh.get(k) for k in ("last_session", "holding", "pending",
                                                                          "value", "fi_only", "switches")}}


# ------------------------------------------------------------------ nightly hook (fund_live.py --plan)
def nightly(plan: dict, get=None) -> dict:
    """after tonight's War2 plan: refresh the fund selection on a rebalance night (or when missing / older than
    35 days) and advance the shadow.  Never raises; never orders."""
    res = {}
    try:
        cfg = config()
        st = load_state()
        old = True
        try:
            old = (datetime.now() - datetime.strptime(st.get("selected_at_tehran", ""), "%Y-%m-%d %H:%M")).days > 35
        except Exception:
            pass
        if plan.get("action") == "rebalance" or not selected(st) or old:
            st = refresh_selection(cfg, get)
            res["selection"] = [f["sym"] for f in selected(st)]
        if cfg["shadow"]:
            try:
                res["shadow"] = shadow_update(get)
            except Exception as exc:
                res["shadow_error"] = str(exc)[:160]
                log("shadow_error", error=str(exc)[:160])
    except Exception as exc:
        res["error"] = str(exc)[:160]
        log("nightly_error", error=str(exc)[:160])
    return res


def status() -> dict:
    st = load_state()
    return {"config": config(), "selected": selected(st), "selected_at": st.get("selected_at_tehran"),
            "owned": st.get("owned") or {}, "shadow": _read(SH_STATE)}


if __name__ == "__main__":
    a = sys.argv[1:]
    if "--refresh" in a:
        print(json.dumps([f["sym"] for f in selected(refresh_selection(force=True))], ensure_ascii=False))
    elif "--shadow" in a:
        print(json.dumps(shadow_update(), ensure_ascii=False, default=str))
    elif "--nightly" in a:
        print(json.dumps(nightly(_read(STATE / "fund_plan.json")), ensure_ascii=False, default=str))
    else:
        print(json.dumps(status(), ensure_ascii=False, indent=1, default=str))
