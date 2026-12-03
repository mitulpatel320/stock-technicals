"""Turn data/technicals.json into compact rows for the watchlist dashboard.

Usage: python scripts/dashboard_tech.py DATE SYMBOL [SYMBOL ...] > tech_today.json
Prints a JSON array, one row per symbol found, with the indicators and a compact
"candles" string: "YYYY-MM-DD|open|high|low|close|volume;..." (last 60 days).
"""
import json
import sys
from pathlib import Path

FIELDS = ["close", "chg_1d_pct", "chg_5d_pct", "chg_1m_pct", "sma20", "sma50", "sma200", "rsi14",
          "macd_hist", "vol_ratio", "pct_from_52w_high", "high_52w", "low_52w",
          "support_20d", "resistance_20d", "trend", "tech_score", "index", "as_of"]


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
        row = {"date": date, "symbol": sym, **{f: s.get(f) for f in FIELDS}}
        row["candles"] = ";".join("|".join("" if v is None else str(v) for v in c) for c in s.get("candles_60d", []))
        rows.append(row)
    missing = sorted(wanted - set(by_sym))
    if missing:
        print("not in scan: " + ", ".join(missing), file=sys.stderr)
    json.dump(rows, sys.stdout, separators=(",", ":"))


if __name__ == "__main__":
    main()
