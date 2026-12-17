"""Extra datasets for the watchlist dashboard, built from this repo's scan files.

  python scripts/dashboard_extras.py sectors DATE                     > sectors_today.json
  python scripts/dashboard_extras.py events DATE SYMBOL [SYMBOL ...]  > events_today.json
  python scripts/dashboard_extras.py track PICKS_JSON TECH_JSON       > track.json
  python scripts/dashboard_extras.py market DATE                      > market_today.json
  python scripts/dashboard_extras.py portfolio DATE OLD_PORTFOLIO_JSON [EXCLUDE,SYMS] > portfolio.json
                                      (OLD_PORTFOLIO_JSON = the dashboard's current portfolio file, or a missing path)

track: for every past "buy"/"more" pick that has a chart plan (from the dashboard's tech
file, same date and symbol), replay the daily candles that came after the pick date:
  - entry triggers on the first of the next 3 trading days whose range touches the entry
    zone, at the open clamped into the zone; otherwise "Not triggered" (or "Waiting");
  - then each day: a low at or below the stop-loss exits there ("Stopped out"; if a day
    touches both stop and target, the stop is assumed first); a high at target 1 books half
    and moves the stop to entry; a high at target 2 exits the rest ("Target 2 hit");
  - after 10 trading days in the trade, exit at that day's close ("Time up").
Return is the average of the two halves, in % of the entry price.
Each trade also gets net_return_pct (after a 0.3% round-trip cost and 20% short-term tax on a gain)
and nifty_same_days (the Nifty 50's move over the same days held); each pick gets nifty_5d.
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


COST_PCT = 0.3      # brokerage, STT, charges and slippage per round trip, % of entry value
STCG_TAX = 0.20     # tax on short-term gains (held 12 months or less)


def net_after(gross_pct):
    """Return after a round-trip cost and short-term tax on a gain (losses are not taxed here)."""
    if gross_pct is None:
        return None
    net = gross_pct - COST_PCT
    return round(net * (1 - STCG_TAX) if net > 0 else net, 2)


def nifty_series():
    try:
        m = load("market.json")
    except FileNotFoundError:
        return {}
    return {d: c for d, c in m.get("history", []) if c is not None}


def nifty_move(series, d_from, d_to=None):
    """% move of the Nifty 50 from the close on/before d_from to the close on/before d_to (or the latest)."""
    if not series:
        return None
    days = sorted(series)
    a = [d for d in days if d <= d_from]
    b = [d for d in days if d <= d_to] if d_to else days
    if not a or not b or b[-1] <= a[-1]:
        return None
    return round((series[b[-1]] / series[a[-1]] - 1) * 100, 2)


def cmd_market(day):
    m = load("market.json")
    n = m["nifty"]
    closes = ";".join(f"{d}|{c}" for d, c in m["history"][-120:])
    s50 = ";".join(f"{d}|{c}" for d, c in m.get("sma50_history", []) if c is not None)
    s200 = ";".join(f"{d}|{c}" for d, c in m.get("sma200_history", []) if c is not None)
    return [{"date": day, "price_date": m["price_date"], **n, "closes": closes, "sma50_series": s50, "sma200_series": s200}]


def cmd_portfolio(day, old_path, size=15, per_industry=3, exclude=()):
    """Monthly quality-momentum portfolio.

    On the first run of a month: from the scan's quality universe, take stocks in an Uptrend with a
    chart score of 5 or more, rank by momentum score (6 and 12-month return over volatility), and keep
    the top `size`, at most `per_industry` from one industry. Stocks kept from last month carry their
    entry price; new ones enter at today's close; ones that left are listed as dropped.
    EXCLUDE: symbols that failed the quality checks (loss-making, high debt, pledge, ASM/GSM, red flags);
    they are skipped at a rebalance.
    Later in the month the list stays fixed; prices, trend and returns are refreshed, and a stock that
    turns to a Downtrend is flagged with an exit alert.
    """
    stocks = {s["symbol"].upper(): s for s in load("technicals.json")["stocks"]}
    try:
        old = json.loads(Path(old_path).read_text()) if old_path and Path(old_path).exists() else []
    except Exception:  # noqa: BLE001
        old = []
    month = day[:7]
    series = nifty_series()
    members_old = [r for r in old if r.get("status") != "Dropped this month"]
    same_month = [r for r in members_old if r.get("month") == month]

    def row(sym, base):
        s = stocks.get(sym)
        close = s["close"] if s else base.get("close")
        entry = base.get("entry_price") or close
        ret = round((close / entry - 1) * 100, 2) if close and entry else None
        out = {**base, "date": day, "symbol": sym, "close": close,
               "name": s.get("name") if s else base.get("name"), "industry": s.get("industry") if s else base.get("industry"),
               "index": s.get("index") if s else base.get("index"),
               "trend": s.get("trend") if s else base.get("trend"), "tech_score": s.get("tech_score") if s else base.get("tech_score"),
               "mom_score": s.get("mom_score") if s else base.get("mom_score"),
               "ret_6m": s.get("ret_6m") if s else base.get("ret_6m"), "ret_12m": s.get("ret_12m") if s else base.get("ret_12m"),
               "entry_price": entry, "ret_since_entry": ret,
               "nifty_since_entry": nifty_move(series, base.get("entry_date") or day)}
        return out

    if same_month:  # mid-month: keep the list, refresh numbers
        rows = []
        for r in old:
            if r.get("month") != month:
                continue
            if r.get("status") == "Dropped this month":
                rows.append({**r, "date": day})
                continue
            nr = row(r["symbol"].upper(), r)
            base_status = "New this month" if r.get("status", "").startswith("New") or r.get("was_new") else "Hold"
            nr["was_new"] = base_status == "New this month"
            nr["status"] = "Exit alert: downtrend" if nr.get("trend") == "Downtrend" else base_status
            rows.append(nr)
        return rows

    # new month: rebalance
    picks, per = [], {}
    excl = {x.strip().upper() for x in exclude if x.strip()}
    cands = [s for s in stocks.values() if s.get("trend") == "Uptrend" and (s.get("tech_score") or 0) >= 5
             and s.get("mom_score") is not None and s["symbol"].upper() not in excl]
    for s in sorted(cands, key=lambda s: s["mom_score"], reverse=True):
        ind = s.get("industry") or "Other"
        if per.get(ind, 0) >= per_industry:
            continue
        per[ind] = per.get(ind, 0) + 1
        picks.append(s["symbol"].upper())
        if len(picks) >= size:
            break
    prev = {r["symbol"].upper(): r for r in members_old if r.get("month") == max((x.get("month", "") for x in members_old), default="")}
    rows = []
    for rank, sym in enumerate(picks, 1):
        carried = prev.get(sym)
        base = {"month": month, "rebalance_date": day, "rank": rank,
                "entry_price": carried.get("entry_price") if carried else stocks[sym]["close"],
                "entry_date": carried.get("entry_date") if carried else day}
        nr = row(sym, base)
        nr["was_new"] = not carried
        nr["status"] = "Hold" if carried else "New this month"
        rows.append(nr)
    for sym, r in prev.items():
        if sym in picks:
            continue
        s = stocks.get(sym)
        exit_p = s["close"] if s else r.get("close")
        rows.append({**r, "month": month, "rebalance_date": day, "date": day, "rank": None, "status": "Dropped this month",
                     "exit_price": exit_p,
                     "ret_since_entry": round((exit_p / r["entry_price"] - 1) * 100, 2) if exit_p and r.get("entry_price") else None})
    return rows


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
    series = nifty_series()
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
               "nifty_5d": nifty_move(series, t.get("as_of", p["date"]), later[4][0]) if len(later) >= 5 else None,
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
        row.update(status=status, return_pct=round(result, 2), days_held=days,
                   net_return_pct=net_after(result),
                   nifty_same_days=nifty_move(series, later[start][0], later[start + days - 1][0] if days else None))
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
    elif cmd == "market":
        res = cmd_market(sys.argv[2])
    elif cmd == "portfolio":
        excl = sys.argv[4].split(",") if len(sys.argv) > 4 else ()
        res = cmd_portfolio(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None, exclude=excl)
    elif cmd == "track":
        res = cmd_track(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
    json.dump(res, sys.stdout, separators=(",", ":"))


if __name__ == "__main__":
    main()
