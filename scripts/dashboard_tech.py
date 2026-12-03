"""Turn data/technicals.json into compact rows for the watchlist dashboard.

Usage: python scripts/dashboard_tech.py DATE SYMBOL [SYMBOL ...] > tech_today.json
Prints a JSON array, one row per symbol found, with the indicators, a rule-based
trade plan (see plan()) and a compact
"candles" string: "YYYY-MM-DD|open|high|low|close|volume;..." (last 60 days).
"""
import json
import sys
from pathlib import Path

FIELDS = ["close", "atr14", "chg_1d_pct", "chg_5d_pct", "chg_1m_pct", "sma20", "sma50", "sma200", "rsi14",
          "macd_hist", "vol_ratio", "pct_from_52w_high", "high_52w", "low_52w",
          "support_20d", "resistance_20d", "trend", "tech_score", "index", "as_of"]


def tick(x: float) -> float:
    """Round to NSE's 0.05 tick."""
    return round(round(x * 20) / 20, 2)


def plan(s: dict) -> dict:
    """Rule-based trade plan from the chart. Swing (5-10 trading days) and intraday variants.

    Swing: entry zone = last close down to 0.6 x ATR lower (not below 20-day support);
    stop-loss = below 20-day support (0.3 x ATR under it) and at least 1 x ATR under the zone,
    capped at 2.5 x ATR; targets at 1.5x and 2.5x the risk.
    Action is "wait" for a downtrend or tech score below 4, and flags risk above 8%.
    Intraday: entry near last close, stop 0.5 x ATR below, targets 0.5 / 0.8 x ATR above.
    """
    c, atr = s.get("close"), s.get("atr14")
    if not c or not atr:
        return {}
    sup, res = s.get("support_20d") or 0, s.get("resistance_20d") or 0
    rsi, trend = s.get("rsi14") or 50, s.get("trend") or ""
    breakout = bool(res) and res > c and c >= res * 0.98
    if breakout:
        lo, hi = res, res + 0.3 * atr
    else:
        lo, hi = max(c - 0.6 * atr, sup if 0 < sup < c else c - 0.6 * atr), c
    mid = (lo + hi) / 2
    stop = min((sup - 0.3 * atr) if sup else lo - atr, lo - atr)
    stop = max(stop, lo - 2.5 * atr)
    risk = mid - stop
    t1, t2 = mid + 1.5 * risk, mid + 2.5 * risk
    risk_pct = risk / mid * 100
    score = s.get("tech_score")
    if trend == "Downtrend":
        action = "Wait: chart is in a downtrend, no fresh buy"
    elif score is not None and score < 4:
        sma20 = s.get("sma20")
        action = (f"Weak chart: wait for a daily close above the 20-day average ({tick(sma20):g})"
                  if sma20 else "Weak chart: wait for it to turn up")
    elif risk_pct > 8:
        action = "Too volatile for a tight stop-loss: skip, or use a much smaller position"
    elif rsi > 75:
        action = f"Overbought: wait for a dip into the entry zone"
    elif breakout:
        action = f"Buy only if it trades above {tick(res):g} (breakout); otherwise wait"
    else:
        action = "Buy in the entry zone; skip if it opens far above it"
    note = ""
    if res and mid < res < t1 and not breakout:
        note = f"Resistance near {tick(res):g} may slow the move before target 1."
    return {
        "plan_action": action,
        "plan_entry_low": tick(lo), "plan_entry_high": tick(hi),
        "plan_stop": tick(stop), "plan_target1": tick(t1), "plan_target2": tick(t2),
        "plan_risk_pct": round(risk_pct, 1),
        "plan_hold": "5-10 trading days. Exit at target, at stop-loss (on a daily close below it), or after 10 days if neither hits.",
        "plan_note": note,
        "i_entry": tick(c), "i_stop": tick(c - 0.5 * atr),
        "i_target1": tick(c + 0.5 * atr), "i_target2": tick(c + 0.8 * atr),
        "i_hold": "Same day only. Exit by 3:15 PM even if no target or stop is hit.",
        **holding(s),
    }


def holding(s: dict) -> dict:
    """Signal for a stock you already own: trailing stop-loss and Hold / Book profit / Exit."""
    c, atr = s.get("close"), s.get("atr14")
    if not c or not atr:
        return {}
    sup, sma50 = s.get("support_20d") or 0, s.get("sma50")
    rsi, trend = s.get("rsi14") or 50, s.get("trend") or ""
    trail = max((sup - 0.3 * atr) if sup else c - 2.5 * atr, c - 2.5 * atr)
    if trend == "Downtrend" or c < trail:
        sig = "Exit: the chart has turned down"
    elif rsi > 75:
        sig = "Book some profit: overbought, keep the rest with the trailing stop"
    elif sma50 and c < sma50:
        sig = "Caution: below the 50-day average, keep a strict stop"
    elif trend == "Uptrend":
        sig = "Hold: uptrend intact"
    else:
        sig = "Hold, watch closely: moving sideways"
    return {"hold_signal": sig, "trail_stop": tick(trail)}


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    date, wanted = sys.argv[1], {s.strip().upper() for s in sys.argv[2:] if s.strip()}
    data = json.loads((Path(__file__).resolve().parent.parent / "data" / "technicals.json").read_text())
    by_sym = {s["symbol"].upper(): s for s in data["stocks"]}
    rows = []
    for sym in sorted(wanted):
        s = by_sym.get(sym)
        if not s:
            continue
        row = {"date": date, "symbol": sym, **{f: s.get(f) for f in FIELDS}, **plan(s)}
        row["candles"] = ";".join("|".join("" if v is None else str(v) for v in c) for c in s.get("candles_60d", []))
        rows.append(row)
    missing = sorted(wanted - set(by_sym))
    if missing:
        print("not in scan: " + ", ".join(missing), file=sys.stderr)
    json.dump(rows, sys.stdout, separators=(",", ":"))


if __name__ == "__main__":
    main()
