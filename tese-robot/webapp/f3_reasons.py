# -*- coding: utf-8 -*-
"""«چرا خریدیم» — why each BOUGHT War2 / F3_QVGM stock was selected (Hark, 2026-11-29).  READ-ONLY for the bot.

Only strategy stocks the broker actually shows as held are explained: positions minus افران / خساپا (manual) and
minus the legacy V3 lots (fund_state.legacy_v3, e.g. آباد), restricted to names of the committed F3 target or with a
submitted F3 buy in state/fund_orders.jsonl.  Candidates that are not bought yet are NOT shown.

Numbers come from the bot's own files and caches, nothing is fetched and nothing is written inside WarRobot:
    state/fund_state.json            committed target, last_rebalance_session (the selection session)
    state/fund_plan.json             nightly plan: ranked_top, risk (War2 cost / stop per held name)
    state/fund_orders.jsonl          the F3 buy orders (first submitted buy = entry day, "F3_QVGM target #k")
    state/webdata/portfolio.json     broker positions (avg cost, price)          via f3_data.positions_snapshot
    state/fund_cache/prices/*.json   TSETMC daily history (liquidity, momentum, market cap)   read only
    state/fund_cache/rahavard/*      rahavard365 EPS reports + annual ROE                      read only
The ranker itself (strategy_fund.rank / fund_data.snapshot / fund_live.price_features) is imported and re-run on the
cached data, twice: point-in-time at the selection session (only reports published by then) and at the latest
session.  The selection-time block is frozen in webapp/cache/f3_reasons_snap.json the first time a name is seen held,
so later re-ranks never rewrite why it was bought.
"""
from __future__ import annotations

import json
import math
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import f3_data as F3

WAR = F3.WAR
STATE = F3.STATE
HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
OUT = CACHE / "f3_reasons.json"
SNAP = CACHE / "f3_reasons_snap.json"
FEE_BUY = F3.FEE_BUY
MAX_AGE_S = 3 * 3600

_lock = threading.Lock()
_state = {"running": False, "error": None}


def _nan(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def _r(x, nd=4):
    return None if _nan(x) else round(float(x), nd)


def _iso(s: int) -> str:
    s = str(s)
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


# ------------------------------------------------------------------ which names are "bought strategy stocks"
def held_strategy(positions: dict | None = None) -> dict:
    st = F3._read(STATE / "fund_state.json")
    plan = F3._read(STATE / "fund_plan.json")
    pos_at, pos = F3.positions_snapshot()
    if positions is not None:                     # offline test hook only (never used by the live page)
        pos_at, pos = "mock", positions
    legacy = {F3.norm(s) for s in (st.get("legacy_v3") or [])}
    manual = {F3.AFRAN, F3.KHSAPA}
    target = [F3.norm(s) for s in (st.get("target") or plan.get("target") or [])]
    buys = {}
    for e in F3._jsonl(STATE / "fund_orders.jsonl", last=20000):
        if e.get("event") != "order" or str(e.get("side") or "buy") != "buy" or e.get("dry"):
            continue
        if not e.get("submitted"):
            continue
        s = F3.norm(e.get("symbol"))
        if s and s not in buys:
            buys[s] = {"at": str(e.get("at_tehran") or "")[:16], "reason": e.get("reason"),
                       "price": F3._f(e.get("price")), "qty": F3._f(e.get("qty"))}
    held = {s: p for s, p in pos.items()
            if s not in manual and s not in legacy and (s in target or s in buys)}
    return {"pos_at": pos_at, "held": held, "buys": buys, "target": target, "st": st, "plan": plan}


# ------------------------------------------------------------------ re-run of the ranker on the cached data
def _ttm_eps(k: dict, FD) -> tuple:
    """per-share TTM EPS from the known reports (same construction as fund_data.eps_snapshot, on EPS)."""
    if not k:
        return None, None
    fy, m = max(k, key=lambda z: (z[0], z[1]))
    cur = k[(fy, m)]
    pf = FD._prev_fy(sorted({f for f, _ in k}), fy)
    if m == 12:
        return cur["eps"], "exact"
    if pf and (pf, 12) in k and (pf, m) in k:
        return cur["eps"] + k[(pf, 12)]["eps"] - k[(pf, m)]["eps"], "exact"
    return cur["eps"] * 12.0 / m, "annualised"


def _fund_detail(FD, events: list, asof: str) -> dict:
    k = FD._known(events, asof)
    if not k:
        return {}
    fy, m = max(k, key=lambda z: (z[0], z[1]))
    cur = k[(fy, m)]
    pf = FD._prev_fy(sorted({f for f, _ in k}), fy)
    prev = k.get((pf, m)) if pf else None
    ttm_now, how_now = _ttm_eps(k, FD)
    ago = (datetime.strptime(asof, "%Y-%m-%d") - timedelta(days=365)).strftime("%Y-%m-%d")
    k_ago = FD._known(events, ago)
    ttm_ago, how_ago = _ttm_eps(k_ago, FD)
    sn_now = FD.eps_snapshot(events, asof)
    sn_ago = FD.eps_snapshot(events, ago)
    pub_cur = max((x["pub"] for x in events if x["fy"] == fy and x["m"] == m and x["pub"] <= asof), default=None)
    return {
        "fy": fy, "months": m, "pub": pub_cur, "cum_eps": cur["eps"], "capital": cur["capital"],
        "prev_fy": pf, "prev_cum_eps": prev["eps"] if prev else None,
        "cum_np": cur["np"], "prev_cum_np": prev["np"] if prev else None,
        "ttm_eps": ttm_now, "ttm_how": how_now, "ttm_eps_ago": ttm_ago, "ttm_ago_how": how_ago, "ago_asof": ago,
        "np_ttm": _r(sn_now.get("np_ttm"), 0), "np_ttm_ago": _r(sn_ago.get("np_ttm"), 0),
        "ttm_exact": bool(sn_now.get("ttm_exact")), "n_reports": sn_now.get("n_reports"),
        "loss_reports": sn_now.get("loss_reports"),
    }


def _rank_at(ctx: dict, S: int | None, syms: set) -> dict:
    FD, FLV, SF, cfg, uni, H, rc = ctx["FD"], ctx["FLV"], ctx["SF"], ctx["cfg"], ctx["uni"], ctx["H"], ctx["rc"]
    sess_all = ctx["sessions"]
    sessions = [d for d in sess_all if S is None or d <= S]
    asof = _iso(sessions[-1])
    rows, liquid, detail, why_out = [], 0, {}, {}
    for ins, sym in uni.items():
        if ins not in H:
            continue
        hrows = H[ins] if S is None else [r for r in H[ins] if r[0] <= S]
        nsym = FLV.FL.norm(sym)
        pf = FLV.price_features(hrows, sessions, cfg) if hrows else None
        if not pf or not pf["liquid"]:
            if nsym in syms:
                why_out[nsym] = {"liquid": False, "val60": _r((pf or {}).get("val60"), 0),
                                 "traded_frac": _r((pf or {}).get("traded_frac"), 3),
                                 "halted": bool(pf) and sessions[-1] not in pf["by"],
                                 "last_day": (pf or {}).get("last_day")}
            continue
        liquid += 1
        row = dict(sym=nsym, ins=ins, liquid=True, mom=pf["mom"], flow=math.nan, np_ttm=math.nan,
                   mcap=math.nan, yoy=math.nan, roe=math.nan, close=pf["last_close"], val60=pf["val60"],
                   traded_frac=pf["traded_frac"])
        eps = rc.eps(sym)
        roe = rc.roe(sym) if eps else []
        sn = FD.snapshot(eps, roe, None, asof) if eps else None
        if sn and sn.get("pub"):
            row.update(np_ttm=sn["np_ttm"], yoy=sn["yoy"], roe=sn["roe"], src=sn["source"], pub=sn["pub"])
            row["mcap"] = FLV.market_cap(pf, sessions, sn["capital"], sn["pub"])
        rows.append(row)
        if nsym in syms:
            d = {"val60": pf["val60"], "traded_frac": pf["traded_frac"], "close": pf["last_close"],
                 "close_day": pf["last_day"]}
            if len(sessions) > cfg.mom_lb:
                a, b = sessions[-1 - cfg.mom_lb], sessions[-1 - cfg.mom_skip]
                d.update(mom_from=a, mom_to=b)
            d["fund"] = _fund_detail(FD, eps, asof) if eps else {}
            detail[nsym] = d
    ranked = SF.rank(rows, cfg)
    pct = {f: SF.pct_rank([r.get(f, math.nan) for r in ranked]) for f in cfg.factors}
    out = {}
    for i, r in enumerate(ranked):
        if r["sym"] not in syms:
            continue
        d = detail.get(r["sym"], {})
        out[r["sym"]] = {
            "in_rank": True, "rank": r["rank"], "score": _r(r["score"]), "n_ranked": len(ranked),
            "ey": _r(r["ey"]), "pe": _r(1 / r["ey"], 2) if not _nan(r["ey"]) and r["ey"] > 0 else None,
            "yoy": _r(r.get("yoy")), "roe": _r(r.get("roe")), "mom": _r(r.get("mom")),
            "pct": {f: _r(pct[f][i], 3) for f in cfg.factors},
            "np_ttm": _r(r.get("np_ttm"), 0), "mcap": _r(r.get("mcap"), 0), "src": r.get("src"), "pub": r.get("pub"),
            "val60": _r(d.get("val60"), 0), "traded_frac": _r(d.get("traded_frac"), 3), "close": d.get("close"),
            "close_day": d.get("close_day"), "mom_from": d.get("mom_from"), "mom_to": d.get("mom_to"),
            "fund": d.get("fund") or {},
        }
    for s in syms:
        if s in out:
            continue
        if s in why_out:
            out[s] = dict(why_out[s], in_rank=False, reason="halted" if why_out[s].get("halted") else "not_liquid")
            continue
        r = next((x for x in rows if x["sym"] == s), None)
        if r is None:
            out[s] = {"in_rank": False, "reason": "no_data"}
            continue
        npt, mc = r.get("np_ttm"), r.get("mcap")
        why = "no_fund" if _nan(npt) else ("loss" if npt <= 0 else ("pe" if (not _nan(mc) and mc / npt > cfg.pe_max)
                                                                       else "gate"))
        out[s] = {"in_rank": False, "reason": why, "np_ttm": _r(npt, 0), "mcap": _r(mc, 0),
                  "pe": _r(mc / npt, 2) if not _nan(npt) and npt > 0 and not _nan(mc) else None,
                  "fund": (detail.get(s) or {}).get("fund") or {}}
    return {"session": sessions[-1], "asof": asof, "n_ranked": len(ranked), "liquid": liquid, "rows": out}


SYMINS = CACHE / "f3_symins.json"
SEARCH = "https://cdn.tsetmc.com/api/Instrument/GetInstrumentSearch/"


def _lookup_ins(missing: list, FLV, FN) -> dict:
    """held names missing from today's market watch (e.g. a halted symbol): insCode via the TSETMC search
    (read-only GET, cached in webapp/cache/f3_symins.json); used only when the bot's price cache has its history."""
    import urllib.parse
    import urllib.request
    known = F3._read(SYMINS)
    out, changed = {}, False
    for s in missing:
        ins = known.get(s)
        if not ins:
            try:
                req = urllib.request.Request(SEARCH + urllib.parse.quote(s), headers={"User-Agent": "Mozilla/5.0"})
                d = json.loads(urllib.request.urlopen(req, timeout=15).read())
                for x in d.get("instrumentSearch") or []:
                    if FLV.FL.norm(x.get("lVal18AFC")) == s and (FN.FCACHE / "prices" / f"{x.get('insCode')}.json").exists():
                        ins = str(x["insCode"])
                        break
            except Exception:
                ins = None
            if ins:
                known[s], changed = ins, True
        if ins and (FN.FCACHE / "prices" / f"{ins}.json").exists():
            out[ins] = s
    if changed:
        try:
            CACHE.mkdir(parents=True, exist_ok=True)
            SYMINS.write_text(json.dumps(known, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return out


def compute(syms: list, sel_session) -> dict:
    import f3_funnel as FN
    FD, FLV, SF = FN._imports()
    _, cfg = SF.load_config(WAR / "config.json")
    uni = dict(FN._universe(FLV))
    have = {FLV.FL.norm(v) for v in uni.values()}
    not_in_mw = [s for s in syms if s not in have]
    if not_in_mw:
        uni.update(_lookup_ins(not_in_mw, FLV, FN))
    H = {}
    for ins in uni:
        rows = FN._hist(ins)
        if rows:
            H[ins] = rows
    cnt: dict = {}
    for rows in H.values():
        for r in rows:
            if r[3] > 0:
                cnt[r[0]] = cnt.get(r[0], 0) + 1
    sessions = sorted(d for d, n in cnt.items() if n >= 20)
    ctx = {"FD": FD, "FLV": FLV, "SF": SF, "cfg": cfg, "uni": uni, "H": H, "sessions": sessions,
           "rc": FN._ReadOnlyRahavard(FD, FN.FCACHE / "rahavard")}
    ss = set(syms)
    now = _rank_at(ctx, None, ss)
    sel = _rank_at(ctx, int(sel_session), ss) if sel_session else None
    return {"computed_at": F3.tehran_now().strftime("%Y-%m-%d %H:%M"), "syms": sorted(ss),
            "sel_session": sel_session, "now": now, "sel": sel, "not_in_mw": not_in_mw,
            "cfg": {"pe_max": cfg.pe_max, "n_hold": cfg.n_hold, "buffer": cfg.buffer,
                    "rebalance_sessions": cfg.rebalance_sessions, "min_value_rial": cfg.min_value_rial,
                    "min_traded_frac": cfg.min_traded_frac, "mom_lb": cfg.mom_lb, "mom_skip": cfg.mom_skip,
                    "factors": list(cfg.factors), "variant": cfg.variant}}


def _job(syms, sel_session, out_path: Path):
    try:
        d = compute(syms, sel_session)
        CACHE.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(d, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        _state["error"] = None
    except Exception as exc:
        _state["error"] = str(exc)[:200]
    finally:
        _state["running"] = False


def _cached(syms: list, sel_session, out_path: Path = OUT, wait: bool = False):
    d = F3._read(out_path)
    plan_p = STATE / "fund_plan.json"
    fresh = bool(d) and sorted(d.get("syms") or []) == sorted(syms) and str(d.get("sel_session")) == str(sel_session) \
        and out_path.stat().st_mtime >= (plan_p.stat().st_mtime if plan_p.exists() else 0) \
        and time.time() - out_path.stat().st_mtime < MAX_AGE_S
    if fresh:
        return d, False
    if wait:
        _job(syms, sel_session, out_path)
        return F3._read(out_path), False
    with _lock:
        if not _state["running"]:
            _state["running"] = True
            threading.Thread(target=_job, args=(syms, sel_session, out_path), daemon=True).start()
    ok = bool(d) and set(syms) <= set(d.get("syms") or [])
    return (d if ok else {}), True


# ------------------------------------------------------------------ Persian text
_FA = str.maketrans("0123456789,.-", "۰۱۲۳۴۵۶۷۸۹٬٫−")


def fa(x) -> str:
    return str(x).translate(_FA)


def num(v, nd=0) -> str:
    if _nan(v):
        return "—"
    return fa(f"{v:,.{nd}f}")


def pc(v, nd=1, sign=False) -> str:
    if _nan(v):
        return "—"
    return fa(f"{v * 100:+.{nd}f}" if sign else f"{v * 100:.{nd}f}") + "٪"


def bn(v) -> str:            # rial, readable scale, always ریال
    if _nan(v):
        return "—"
    a = abs(v)
    if a >= 1e12:
        return num(v / 1e12, 1) + " هزار میلیارد ریال"
    if a >= 1e9:
        return num(v / 1e9, 1) + " میلیارد ریال"
    return num(v / 1e6, 1) + " میلیون ریال"


def g2j(gy: int, gm: int, gd: int) -> tuple:
    """gregorian -> jalali (standard arithmetic conversion, no dependency)."""
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = 355666 + (365 * gy) + ((gy2 + 3) // 4) - ((gy2 + 99) // 100) + ((gy2 + 399) // 400) + gd + g_d_m[gm - 1]
    jy = -1595 + (33 * (days // 12053))
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm, jd_ = 1 + days // 31, 1 + days % 31
    else:
        jm, jd_ = 7 + (days - 186) // 30, 1 + (days - 186) % 30
    return jy, jm, jd_


def jdate(iso) -> str:
    try:
        d = datetime.strptime(str(iso)[:10], "%Y-%m-%d")
        y, m, dd = g2j(d.year, d.month, d.day)
        return fa(f"{y}/{m:02d}/{dd:02d}")
    except Exception:
        return fa(str(iso or "—")[:10])


def jsess(s) -> str:
    return jdate(_iso(s)) if s else "—"


FACT_FA = {"ey": "بازده سود (E/P)", "yoy": "رشد سود (YoY)", "roe": "بازده حقوق صاحبان سهام (ROE)",
           "mom": "مومنتوم ۶ ماهه"}
OUT_FA = {"not_liquid": "در جهان نقدشونده نبود", "halted": "در آخرین جلسه معامله نشد (نماد بسته/متوقف بود)", "no_fund": "دادهٔ بنیادی نداشت", "loss": "سود TTM منفی بود",
          "pe": "P/E بالاتر از سقف", "gate": "از فیلتر کیفیت رد شد", "no_data": "سابقهٔ قیمت نداشت"}


def _pct_txt(p) -> str:
    return "—" if _nan(p) else f"صدک {fa(round(p * 100))} از ۱۰۰"


def explain(sym: str, b: dict, cfgd: dict) -> list:
    """selection block -> [{"k": key, "title", "lines": [..], "ok": bool}]"""
    if not b:
        return []
    if not b.get("in_rank"):
        return [{"k": "out", "title": "در این رتبه‌بندی نبود", "ok": False,
                 "lines": [f"{sym} در این تاریخ {OUT_FA.get(b.get('reason'), 'رتبه نگرفت')}."]}]
    f = b.get("fund") or {}
    pemax = cfgd.get("pe_max") or 40
    n = b.get("n_ranked")
    out = []
    # 1) quality gate: TTM profit > 0, 0 < P/E <= pe_max
    g = [f"سود خالص ۱۲ ماه اخیر (TTM) {bn(b.get('np_ttm'))} و مثبت است"
         + (" (TTM دقیق از گزارش‌های فصلی)" if f.get("ttm_exact") else " (TTM سالانه‌شده از گزارش میان‌دوره‌ای)") + ".",
         f"ارزش بازار حدود {bn(b.get('mcap'))} → P/E (TTM) = {num(b.get('pe'), 1)}؛ زیر سقف {fa(int(pemax))} "
         f"و بزرگ‌تر از صفر، پس از فیلتر کیفیت عبور کرد."]
    out.append({"k": "gate", "title": "فیلتر کیفیت: سود مثبت و P/E مجاز", "ok": True, "lines": g})
    # 2) E/P
    out.append({"k": "ey", "title": f"بازده سود E/P = {pc(b.get('ey'))}", "ok": True, "lines": [
        f"به ازای هر ۱۰۰ ریال قیمت، {num((b.get('ey') or 0) * 100, 1)} ریال سود سالانه (معکوس P/E = {num(b.get('pe'), 1)}).",
        f"در میان {num(n)} سهم واجد شرایط: {_pct_txt((b.get('pct') or {}).get('ey'))} (هرچه بالاتر ارزان‌تر)."]})
    # 3) EPS growth
    gl = []
    if f.get("ttm_eps") is not None and f.get("ttm_eps_ago") is not None and f["ttm_eps_ago"] != 0:
        gr = f["ttm_eps"] / f["ttm_eps_ago"] - 1 if f["ttm_eps_ago"] > 0 else None
        gl.append(f"سود هر سهم TTM از {num(f['ttm_eps_ago'])} ریال (یک سال قبل، {jdate(f.get('ago_asof'))}) به "
                  f"{num(f['ttm_eps'])} ریال رسیده" + (f"، رشد {pc(gr, 1, True)}" if gr is not None else
                                                       ("؛ یعنی از زیان به سود برگشته" if f["ttm_eps_ago"] < 0 < f["ttm_eps"] else "")) + ".")
    elif f.get("ttm_eps") is not None:
        gl.append(f"سود هر سهم TTM اکنون {num(f['ttm_eps'])} ریال؛ گزارش کافی برای TTM یک سال قبل نبود.")
    if f.get("prev_cum_eps") is not None:
        gl.append(f"سود تجمعی {fa(f.get('months'))} ماههٔ سال مالی منتهی به {jdate(f.get('fy'))}: {num(f.get('cum_eps'))} ریال "
                  f"در برابر {num(f.get('prev_cum_eps'))} ریال در همین دورهٔ سال قبل؛ رشد سود خالص (فاکتور YoY) = "
                  f"{pc(b.get('yoy'), 1, True)}.")
    elif not _nan(b.get("yoy")):
        gl.append(f"رشد سود خالص نسبت به دورهٔ مشابه سال قبل (فاکتور YoY) = {pc(b.get('yoy'), 1, True)}.")
    else:
        gl.append("دورهٔ مشابه سال قبل در دسترس نبود؛ این فاکتور خنثی (صدک ۵۰) حساب شد.")
    if f.get("pub"):
        gl.append(f"آخرین گزارش استفاده‌شده: منتشرشده {jdate(f['pub'])} (منبع: {b.get('src') or 'rahavard'}).")
    gl.append(f"{_pct_txt((b.get('pct') or {}).get('yoy'))}.")
    out.append({"k": "yoy", "title": f"رشد EPS سالانه = {pc(b.get('yoy'), 1, True)}", "ok": True, "lines": gl})
    # 4) ROE
    rl = ([f"بازده حقوق صاحبان سهام {pc(b.get('roe'))} (آخرین نسبت سالانهٔ منتشرشده)؛ یعنی شرکت با هر ۱۰۰ ریال سرمایهٔ "
           f"سهامداران حدود {num((b.get('roe') or 0) * 100)} ریال سود ساخته."] if not _nan(b.get("roe"))
          else ["ROE در دسترس نبود؛ خنثی (صدک ۵۰) حساب شد."])
    rl.append(f"{_pct_txt((b.get('pct') or {}).get('roe'))}.")
    out.append({"k": "roe", "title": f"ROE = {pc(b.get('roe'))}", "ok": True, "lines": rl})
    # 5) momentum
    ml = [f"بازده کل (با تعدیل افزایش سرمایه/سود نقدی) از {jsess(b.get('mom_from'))} تا {jsess(b.get('mom_to'))} "
          f"(۱۲۶ تا ۵ جلسه قبل): {pc(b.get('mom'), 1, True)}.",
          f"{_pct_txt((b.get('pct') or {}).get('mom'))}؛ ۵ جلسهٔ آخر عمداً کنار گذاشته می‌شود تا نوسان کوتاه‌مدت اثر نگذارد."]
    out.append({"k": "mom", "title": f"مومنتوم ۶ ماهه = {pc(b.get('mom'), 1, True)}", "ok": True, "lines": ml})
    # 6) liquidity
    mv = cfgd.get("min_value_rial") or 20e9
    out.append({"k": "liq", "title": "فیلتر نقدشوندگی", "ok": True, "lines": [
        f"میانگین ارزش معاملات روزانه در ۶۰ جلسهٔ اخیر {bn(b.get('val60'))} (حداقل لازم {bn(mv)}).",
        f"در {pc(b.get('traded_frac'), 0)} از ۶۰ جلسه معامله شده (حداقل {pc(cfgd.get('min_traded_frac') or .8, 0)})."]})
    # 7) composite
    p = b.get("pct") or {}
    parts = " + ".join(f"{fa(round((p.get(k_) or .5) * 100))}" for k_ in (cfgd.get("factors") or ["ey", "yoy", "roe", "mom"]))
    out.append({"k": "rank", "title": f"رتبهٔ ترکیبی {num(b.get('rank'))} از {num(n)}", "ok": True, "lines": [
        f"امتیاز = میانگین چهار صدک (E/P، رشد، ROE، مومنتوم) = ({parts}) ÷ ۴ = {num((b.get('score') or 0) * 100, 1)} از ۱۰۰.",
        f"{fa(cfgd.get('n_hold') or 10)} سهم برتر خریده می‌شوند؛ سهم خریده‌شده تا وقتی رتبه‌اش ≤ {fa(cfgd.get('buffer') or 20)} "
        f"بماند در ری‌بالانس بعدی نگه داشته می‌شود."]})
    return out


# ------------------------------------------------------------------ dashboard payload
def payload(positions: dict | None = None, wait: bool = False, out_path: Path = OUT, snap_path: Path = SNAP) -> dict:
    h = held_strategy(positions)
    held, st, plan = h["held"], h["st"], h["plan"]
    base = {"ok": True, "pos_at": F3.server_to_tehran(h["pos_at"]) if h["pos_at"] not in ("", "mock") else h["pos_at"],
            "target": h["target"], "cards": [], "open_buys": []}
    # open (unfilled) strategy orders today -> shown in the empty state only as context
    day = F3.tehran_now().strftime("%Y-%m-%d")
    tset = set(h["target"])
    seen = set()
    om = F3._read(STATE / "order_monitor.json")
    for o in (om.get("open_orders") or []):
        s = F3.norm(o.get("symbol"))
        if s in tset and s not in held and "خرید" in str(o.get("side") or "") and s not in seen:
            seen.add(s)
            base["open_buys"].append({"symbol": s, "qty": F3._f(o.get("qty")), "executed": F3._f(o.get("executed"), 0),
                                      "price": F3._f(o.get("price")), "time": o.get("time")})
    for s, b in h["buys"].items():
        if s not in held and s not in seen and str(b.get("at") or "")[:10] == day:
            seen.add(s)
            base["open_buys"].append({"symbol": s, "qty": b.get("qty"), "executed": None, "price": b.get("price"),
                                      "time": str(b.get("at") or "")[11:16]})
    for b in base["open_buys"]:
        t = []
        if b.get("qty"):
            t.append(f"{num(b['qty'])} سهم")
        if b.get("price"):
            t.append(f"به قیمت {num(b['price'])} ریال")
        if b.get("executed") is not None:
            t.append(f"اجراشده {num(b['executed'])}")
        b["fa"] = " ".join(t)
    base["open_names"] = "، ".join(b["symbol"] for b in base["open_buys"])
    if not held:
        return base
    syms = sorted(held)
    sel_session = st.get("last_rebalance_session")
    data, refreshing = _cached(syms, sel_session, out_path, wait)
    base["refreshing"] = refreshing
    base["error"] = _state.get("error")
    cfgd = (data or {}).get("cfg") or {}
    W2 = F3.war2_cfg(F3._fund_cfg())
    risk = {F3.norm(r.get("symbol")): r for r in (plan.get("risk") or [])}
    snap = F3._read(snap_path) if snap_path else {}
    changed = False
    reb_n = int(cfgd.get("rebalance_sessions") or 21)
    since = plan.get("sessions_since_rebalance")
    for s in syms:
        p = held[s]
        sel = ((data or {}).get("sel") or {}).get("rows", {}).get(s) if data else None
        now = ((data or {}).get("now") or {}).get("rows", {}).get(s) if data else None
        frozen = (snap or {}).get(s)
        if sel and not frozen and snap_path is not None and data:
            frozen = {"frozen_at": F3.tehran_now().strftime("%Y-%m-%d %H:%M"), "session": data["sel"]["session"],
                      "block": sel, "cfg": cfgd}
            snap[s] = frozen
            changed = True
        sel_block = (frozen or {}).get("block") or sel
        avg_raw = p.get("avg_raw") or 0
        rk = risk.get(s) or {}
        cost = F3._f(rk.get("cost_ps")) or (avg_raw * (1 + FEE_BUY) if avg_raw else None)
        stop = F3._f(rk.get("stop_price")) or (cost * (1 - W2["stop_pct"] / 100) if cost and W2["active"] else None)
        px = F3._f(p.get("price"))
        bi = h["buys"].get(s) or {}
        card = {
            "symbol": s, "qty": p.get("qty"), "value": p.get("value"), "price": px, "avg_raw": avg_raw,
            "entry_cost": cost, "stop": stop, "stop_pct": W2["stop_pct"], "stop_active": W2["active"],
            "stop_dist": ((px - stop) / px * 100) if px and stop else None,
            "pnl_pct": ((px / cost - 1) * 100) if px and cost else None,
            "buy_at": bi.get("at"), "buy_reason": bi.get("reason"),
            "sel_session": (frozen or {}).get("session") or sel_session,
            "sel_session_fa": jsess((frozen or {}).get("session") or sel_session),
            "now_session_fa": jsess(((data or {}).get("now") or {}).get("session")),
            "buy_at_fa": (jdate(bi["at"][:10]) + " " + fa(bi["at"][11:16])) if bi.get("at") else None,
            "sel_src": "frozen" if frozen else ("reconstructed" if sel else "none"),
            "frozen_at": (frozen or {}).get("frozen_at"),
            "rank_sel": (sel_block or {}).get("rank"), "rank_now": (now or {}).get("rank"),
            "n_now": ((data or {}).get("now") or {}).get("n_ranked"),
            "now_session": ((data or {}).get("now") or {}).get("session"),
            "reasons": explain(s, sel_block, (frozen or {}).get("cfg") or cfgd) if sel_block else [],
            "now": now or {}, "sel": sel_block or {},
            "reb_since": since, "reb_left": max(0, reb_n - int(since or 0)) if since is not None else None,
            "reb_of": reb_n, "buffer": cfgd.get("buffer") or 20,
        }
        sb, nb = card["sel"], card["now"]
        card["hold_ok"] = bool(card["rank_now"]) and card["rank_now"] <= card["buffer"]
        card["not_in_mw"] = s in ((data or {}).get("not_in_mw") or [])
        card["now_out_fa"] = None if nb.get("in_rank") else (OUT_FA.get(nb.get("reason")) or "رتبه نگرفت")
        if nb.get("reason") == "halted" and nb.get("last_day"):
            card["now_out_fa"] += f"؛ آخرین معامله {jsess(nb['last_day'])}"

        def _cmp(label, key, f_):
            return {"label": label, "sel": f_(sb.get(key)) if sb.get("in_rank") else "—",
                    "now": f_(nb.get(key)) if nb.get("in_rank") else "—"}
        card["compare"] = [
            _cmp("رتبهٔ ترکیبی", "rank", lambda v: num(v)),
            _cmp("امتیاز (از ۱۰۰)", "score", lambda v: num((v or 0) * 100, 1)),
            _cmp("E/P", "ey", lambda v: pc(v)),
            _cmp("P/E (TTM)", "pe", lambda v: num(v, 1)),
            _cmp("رشد سود YoY", "yoy", lambda v: pc(v, 1, True)),
            _cmp("ROE", "roe", lambda v: pc(v)),
            _cmp("مومنتوم ۶ ماهه", "mom", lambda v: pc(v, 1, True)),
            _cmp("ارزش معاملات روزانه (میلیارد ریال)", "val60", lambda v: num((v or 0) / 1e9, 0)),
        ]
        card["fa"] = {
            "qty": num(card["qty"]), "avg": num(avg_raw), "cost": num(cost), "stop": num(stop), "price": num(px),
            "stop_dist": (fa(f"{card['stop_dist']:.1f}") + "٪") if card["stop_dist"] is not None else "—",
            "pnl": (fa(f"{card['pnl_pct']:+.2f}") + "٪") if card["pnl_pct"] is not None else "—",
            "stop_pct": fa(f"{W2['stop_pct']:g}") + "٪", "value": bn(card["value"]),
            "rank_sel": num(card["rank_sel"]) if card["rank_sel"] else "—",
            "rank_now": num(card["rank_now"]) if card["rank_now"] else "—",
            "n_now": num(card["n_now"]) if card["n_now"] else "—",
            "buffer": fa(card["buffer"]), "reb_left": fa(card["reb_left"]) if card["reb_left"] is not None else "—",
            "reb_since": fa(card["reb_since"]) if card["reb_since"] is not None else "—", "reb_of": fa(reb_n),
            "frozen_at": (jdate(card["frozen_at"][:10]) + " " + fa(card["frozen_at"][11:16])) if card["frozen_at"] else None,
        }
        base["cards"].append(card)
    if changed:
        try:
            CACHE.mkdir(parents=True, exist_ok=True)
            snap_path.write_text(json.dumps(snap, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        except Exception:
            pass
    base["computed_at"] = fa((data or {}).get("computed_at") or "—")
    return base


def safe_payload() -> dict:
    try:
        return payload()
    except Exception as exc:          # the dashboard must never 500 because of this tab
        return {"ok": False, "error": str(exc)[:300], "cards": [], "open_buys": []}


if __name__ == "__main__":
    import sys
    if "--mock" in sys.argv:          # offline test: pretend two target names are held; writes to a temp cache
        tmp = CACHE / "_mock_reasons.json"
        st = F3._read(STATE / "fund_state.json")
        t = [F3.norm(s) for s in (st.get("target") or [])][:2]
        cl = {F3.norm(r.get("sym")): F3._f(r.get("close")) for r in (F3._read(STATE / "fund_plan.json").get("ranked_top") or [])}
        mock = {}
        for s in t:
            c = cl.get(s) or 10000.0
            mock[s] = {"qty": 1000, "value": 1000 * c, "price": c, "avg": c * 0.97, "avg_raw": c * 0.97, "pnl_pct": 3}
        d = payload(mock, wait=True, out_path=tmp, snap_path=None)
        print(json.dumps(d, ensure_ascii=False, indent=1, default=str)[:30000])
    else:
        print(json.dumps(safe_payload(), ensure_ascii=False, indent=1, default=str)[:20000])
