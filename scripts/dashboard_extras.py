"""Extra datasets for the watchlist dashboard, built from this repo's scan files.

  python scripts/dashboard_extras.py sectors DATE                     > sectors_today.json
  python scripts/dashboard_extras.py events DATE SYMBOL [SYMBOL ...]  > events_today.json
  python scripts/dashboard_extras.py track PICKS_JSON TECH_JSON       > track.json

track: for every past "buy"/"more" pick that has a chart plan (from the dashboard's tech
file, same date and symbol), replay the daily candles that came after the pick date:
  - entry triggers on the first of the next 3 trading days whose range touches the entry
    zone, at the open clamped into the zone; otherwise "Not triggered" (or "Waiting");
  - then each day: a low at or below the stop-loss exits there ("Stopped out"; if a day
    touches both stop and target, the stop is assumed first); a high at target 1 books half
    and moves the stop to entry; a high at target 2 exits the rest ("Target 2 hit");
  - after 10 trading days in the trade, exit at that day's close ("Time up").
Return is the average of the two halves, in % of the entry price.
Also, for every pick, ret_5d: the % move from the pick-day close to the close 5 trading days
later (null until 5 days have passed) -- "was the call right?" whether or not it was traded.
"""
import json
import sys
from datetime import date as Date, timedelta
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"


def load(name):
    return json.loads((DATA / name).read_text())


def cmd_sectors(day):
    s = load("sectors.json")
    return [{"date": day, "price_date": s["price_date"], **x} for x in s["sectors"]]


def cmd_events(day, symbols):
    try:
        ev = load("events.json")["events"]
    except FileNotFoundError:
        return []
    want = {x.upper() for x in symbols}
    d0 = Date.fromisoformat(day)
    lo, hi = (d0 - timedelta(days=3)).isoformat(), (d0 + timedelta(days=60)).isoformat()
    rows = []
    for e in ev:
        if e["symbol"].upper() not in want:
            continue
        for kind, key in (("Results", "results_date"), ("Ex-dividend", "ex_dividend_date")):
            d = e.get(key)
            if d and lo <= d <= hi:
                rows.append({"date": day, "symbol": e["symbol"], "event": kind, "event_date": d,
                             "days_away": (Date.fromisoformat(d) - d0).days})
    return sorted(rows, key=lambda r: r["event_date"])


def cmd_track(picks_path, tech_path):
    picks = json.loads(Path(picks_path).read_text())
    tech = {(t["date"], t["symbol"].upper()): t for t in json.loads(Path(tech_path).read_text())}
    candles = {s["symbol"].upper(): s.get("candles_60d", []) for s in load("technicals.json")["stocks"]}
    out = []
    for p in picks:
        if p.get("kind") not in ("buy", "more") or not p.get("symbol"):
            continue
        sym = p["symbol"].upper()
        t = tech.get((p["date"], sym))
        if not t or t.get("plan_stop") is None:
            continue
        lo, hi, stop = t["plan_entry_low"], t["plan_entry_high"], t["plan_stop"]
        t1, t2 = t["plan_target1"], t["plan_target2"]
        later = [c for c in candles.get(sym, []) if c[0] > t.get("as_of", p["date"])]
        row = {"date": p["date"], "symbol": sym, "name": p.get("name"), "kind": p["kind"],
               "rank": p.get("rank"), "score": p.get("score"), "entry_low": lo, "entry_high": hi,
               "stop": stop, "target1": t1, "target2": t2, "entry": None, "exit": None,
               "status": "Waiting", "return_pct": None, "days_held": 0,
               "last_close": later[-1][4] if later else None, "last_date": later[-1][0] if later else None,
               "pick_close": t.get("close"), "close_5d": later[4][4] if len(later) >= 5 else None,
               "ret_5d": round((later[4][4] - t["close"]) / t["close"] * 100, 2) if len(later) >= 5 and t.get("close") else None}
        start = None
        for i, c in enumerate(later[:3]):
            _, o, h, l, cl = c[:5]
            if l <= hi and h >= lo:
                row["entry"], start = min(max(o, lo), hi), i
                break
        if start is None:
            row["status"] = "Not triggered" if len(later) >= 3 else "Waiting"
            out.append(row)
            continue
        e, cur_stop, half_done, result, status = row["entry"], stop, False, None, "Open"
        days = 0
        for c in later[start:]:
            _, o, h, l, cl = c[:5]
            days += 1
            if l <= cur_stop:
                result = (0.5 * (t1 - e) + 0.5 * (cur_stop - e)) / e * 100 if half_done else (cur_stop - e) / e * 100
                status = "Target 1, then stop at entry" if half_done else "Stopped out"
                row["exit"] = cur_stop
                break
            if not half_done and h >= t1:
                half_done, cur_stop, status = True, e, "Target 1 hit"
            if half_done and h >= t2:
                result, status, row["exit"] = (0.5 * (t1 - e) + 0.5 * (t2 - e)) / e * 100, "Target 2 hit", t2
                break
            if days >= 10:
                result = (0.5 * (t1 - e) + 0.5 * (cl - e)) / e * 100 if half_done else (cl - e) / e * 100
                status, row["exit"] = "Time up", cl
                break
        if result is None:
            open_ret = (later[-1][4] - e) / e * 100
            result = 0.5 * (t1 - e) / e * 100 + 0.5 * open_ret if half_done else open_ret
            status = "Open, target 1 booked" if half_done else "Open"
        row.update(status=status, return_pct=round(result, 2), days_held=days)
        out.append(row)
    return out


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    cmd = sys.argv[1]
    if cmd == "sectors":
        res = cmd_sectors(sys.argv[2])
    elif cmd == "events":
        res = cmd_events(sys.argv[2], sys.argv[3:])
    elif cmd == "track":
        res = cmd_track(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
    json.dump(res, sys.stdout, separators=(",", ":"))


if __name__ == "__main__":
    main()
