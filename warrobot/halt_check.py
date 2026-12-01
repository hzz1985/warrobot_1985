"""Is a symbol halted (متوقف / ممنوع) right now?  Hark 2026-12-01, user-approved permanent rule:
F3 buys skip a halted symbol (logged as skipped_halted); its slot's money stays in cash until the
symbol reopens, then the normal fund_orders run buys it again.

Source: TSETMC  cdn.tsetmc.com/api/ClosingPrice/GetClosingPriceInfo/<insCode>
        -> closingPriceInfo.instrumentState.cEtaval / cEtavalTitle
        'A ' = مجاز (tradable); 'IS' = ممنوع-متوقف; any code starting with 'I' (ممنوع...) or a title with
        'متوقف' / 'ممنوع' counts as halted.
Fail-open: if TSETMC cannot be read the symbol is NOT treated as halted (old behaviour: the broker decides).
Results are cached in-process for 5 minutes.  WARROBOT_HALT_CHECK=0 disables the check (always tradable).
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
for p in (BASE, BASE / "src", BASE.parent / "Tse2" / "orderflow", BASE.parent / "TeseRobot" / "src"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

_CACHE: dict[str, tuple[float, dict]] = {}
TTL = 300.0


def state(symbol: str) -> dict:
    """{'symbol', 'halted': bool, 'code', 'title', 'ok': bool (TSETMC answered)}"""
    if os.environ.get("WARROBOT_HALT_CHECK", "1") == "0":
        return {"symbol": symbol, "halted": False, "ok": False, "code": None, "title": "check disabled"}
    now = time.time()
    hit = _CACHE.get(symbol)
    if hit and now - hit[0] < TTL:
        return hit[1]
    out = {"symbol": symbol, "halted": False, "ok": False, "code": None, "title": None}
    try:
        import tsetmc as api
        inst = api.resolve(symbol) or {}
        ic = inst.get("ins_code") or inst.get("insCode")
        if ic:
            d = api._get(f"{api.BASE}/ClosingPrice/GetClosingPriceInfo/{ic}", timeout=12, retries=2) or {}
            ist = ((d.get("closingPriceInfo") or {}).get("instrumentState") or {})
            code = str(ist.get("cEtaval") or "").strip()
            title = str(ist.get("cEtavalTitle") or "").strip()
            if code or title:
                out.update(ok=True, code=code, title=title,
                           halted=code.upper().startswith("I") or ("متوقف" in title) or ("ممنوع" in title))
    except Exception as e:                      # fail-open
        out["error"] = str(e)[:120]
    _CACHE[symbol] = (now, out)
    return out


def is_halted(symbol: str) -> bool:
    return bool(state(symbol).get("halted"))


if __name__ == "__main__":
    import json
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    for s in sys.argv[1:]:
        print(json.dumps(state(s), ensure_ascii=False))
