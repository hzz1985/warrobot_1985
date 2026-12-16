"""Set strategy.idle_cash in WarRobot\\config.json without touching anything else (Hark deploy helper, 2026-12-16).

    python idle_config.py off     add / keep the section with enabled=false
    python idle_config.py on      enabled=true
    python idle_config.py remove  delete the section (= module fully off, same as before the install)
    python idle_config.py show
Keeps the file format (indent 2, CRLF if present, BOM if present); writes atomically.
"""
import json, os, sys
from pathlib import Path

CFG = Path(r"C:\Users\Administrator\Desktop\DeepSeek DeskTop\WarRobot\config.json")
SECTION = {"_comment": "Idle-cash sleeve (Hark, owner-approved 2026-12-16): cash War2 will not use before its next "
                       "rebalance -> the 5 most liquid fixed-income ETFs (equal parts), sold sell_before_sessions "
                       "before the rebalance or when War2 waits for cash; sleeve funds are never War2 positions; "
                       "افران/خساپا never. shadow = paper-only «هم وزن if index > MA50 else fixed income». "
                       "See idle_cash.py / STRATEGY_FUND_HARK.md",
           "enabled": False, "n_funds": 5, "funds": "auto", "min_amount_rial": 100000000, "min_order_rial": 20000000,
           "buffer_rial": 20000000, "buffer_pct": 0.01, "min_sessions_left": 3, "sell_before_sessions": 2,
           "snapshot_max_age_min": 30, "shadow": True}


def main(arg):
    raw = CFG.read_bytes()
    crlf, bom = b"\r\n" in raw, raw.startswith(b"\xef\xbb\xbf")
    d = json.loads(raw.decode("utf-8-sig"))
    s = d.setdefault("strategy", {})
    if arg == "show":
        print(json.dumps(s.get("idle_cash"), ensure_ascii=False)); return 0
    ver, fund = s.get("version"), json.dumps(s.get("fund"), sort_keys=True, ensure_ascii=False)
    if arg == "remove":
        s.pop("idle_cash", None)
    else:
        sec = s.get("idle_cash") or dict(SECTION)
        sec["enabled"] = arg == "on"
        s["idle_cash"] = sec
    assert s.get("version") == ver and json.dumps(s.get("fund"), sort_keys=True, ensure_ascii=False) == fund
    txt = json.dumps(d, ensure_ascii=False, indent=2)
    if crlf:
        txt = txt.replace("\n", "\r\n")
    out = (b"\xef\xbb\xbf" if bom else b"") + txt.encode("utf-8")
    json.loads(out.decode("utf-8-sig"))
    tmp = CFG.with_suffix(".json.idletmp")
    tmp.write_bytes(out)
    os.replace(tmp, CFG)
    print(json.dumps({"ok": True, "version": ver, "idle_cash": (s.get("idle_cash") or {}).get("enabled"),
                      "fund_live_orders": s["fund"].get("live_orders")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "show"))
