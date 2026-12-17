"""Daily technical scan of quality NSE stocks (Nifty 100 + Nifty Midcap 150).

Downloads ~1 year of daily prices with yfinance, computes common indicators
and a 0-10 technical score per stock, and writes data/technicals.json.
Read-only: it never places orders or logs in to any broker.
"""
from __future__ import annotations

import io
import json
import math
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
UNIVERSE_CACHE = DATA / "universe.csv"
OUT = DATA / "technicals.json"
MARKET_OUT = DATA / "market.json"
SECTORS_OUT = DATA / "sectors.json"
EVENTS_OUT = DATA / "events.json"
IST = timezone(timedelta(hours=5, minutes=30))

# Order matters: a stock keeps the first index it appears in.
INDEX_LISTS = {
    "Nifty 50": "ind_nifty50list.csv",
    "Nifty Next 50": "ind_niftynext50list.csv",
    "Midcap 150": "ind_niftymidcap150list.csv",
}
LIST_HOSTS = [
    "https://archives.nseindia.com/content/indices/",
    "https://www.niftyindices.com/IndexConstituent/",
]
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}


def fetch_universe() -> pd.DataFrame:
    """Return columns symbol, name, industry, index. Falls back to the cached list."""
    frames = []
    for label, fname in INDEX_LISTS.items():
        got = None
        for host in LIST_HOSTS:
            try:
                r = requests.get(host + fname, headers=HEADERS, timeout=30)
                if r.ok and "Symbol" in r.text[:500]:
                    got = pd.read_csv(io.StringIO(r.text))
                    break
            except Exception as e:  # noqa: BLE001
                print(f"list fetch failed {host}{fname}: {e}", file=sys.stderr)
        if got is None:
            frames = []
            break
        got = got.rename(columns={"Symbol": "symbol", "Company Name": "name", "Industry": "industry"})
        got["index"] = label
        frames.append(got[["symbol", "name", "industry", "index"]])
    if frames:
        uni = pd.concat(frames).drop_duplicates("symbol", keep="first").reset_index(drop=True)
        DATA.mkdir(exist_ok=True)
        uni.to_csv(UNIVERSE_CACHE, index=False)
        print(f"universe: {len(uni)} stocks from NSE lists")
        return uni
    if UNIVERSE_CACHE.exists():
        uni = pd.read_csv(UNIVERSE_CACHE)
        print(f"universe: using cached list ({len(uni)} stocks)")
        return uni
    sys.exit("Could not download index lists and no cached universe.csv exists.")


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def r(x, nd=2):
    if x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) or math.isinf(x) else round(x, nd)


def analyse(df: pd.DataFrame) -> dict | None:
    df = df.dropna(subset=["Close"])
    if len(df) < 60:
        return None
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    last = c.iloc[-1]
    sma20, sma50 = c.rolling(20).mean().iloc[-1], c.rolling(50).mean().iloc[-1]
    sma200 = c.rolling(200).mean().iloc[-1] if len(c) >= 200 else np.nan
    rsi14 = rsi(c).iloc[-1]
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    hist = (macd - macd.ewm(span=9, adjust=False).mean()).iloc[-1]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(14).mean().iloc[-1]
    vol20 = v.rolling(20).mean().iloc[-2] if len(v) > 21 else np.nan
    vol_ratio = v.iloc[-1] / vol20 if vol20 and vol20 > 0 else np.nan
    chg1d = (last / c.iloc[-2] - 1) * 100
    chg5d = (last / c.iloc[-6] - 1) * 100 if len(c) > 6 else np.nan
    chg1m = (last / c.iloc[-22] - 1) * 100 if len(c) > 22 else np.nan
    hi52, lo52 = h.tail(252).max(), l.tail(252).min()
    support, resistance = l.tail(20).min(), h.tail(20).max()
    # momentum (NSE-style: 6 and 12-month returns scaled by volatility)
    def ret_n(n):
        return (last / c.iloc[-n - 1] - 1) * 100 if len(c) > n else np.nan
    ret_3m, ret_6m, ret_12m = ret_n(63), ret_n(126), ret_n(252)
    vol_1y = c.pct_change().tail(252).std() * math.sqrt(252) * 100
    mom_score = np.nan
    if vol_1y and not np.isnan(vol_1y) and vol_1y > 0 and not np.isnan(ret_6m) and not np.isnan(ret_12m):
        mom_score = 0.5 * ret_6m / vol_1y + 0.5 * ret_12m / vol_1y

    score = 0.0
    if not np.isnan(sma200) and last > sma200:
        score += 2
    if last > sma50:
        score += 1.5
    if last > sma20:
        score += 1
    if not np.isnan(sma200) and sma50 > sma200:
        score += 1
    if 50 <= rsi14 <= 70:
        score += 2
    elif 40 <= rsi14 < 50:
        score += 1
    elif rsi14 > 75:
        score -= 1
    if hist > 0:
        score += 1
    if not np.isnan(vol_ratio) and vol_ratio >= 1.5 and chg1d > 0:
        score += 1
    if last >= hi52 * 0.95:
        score += 0.5
    score = max(0.0, min(10.0, score))

    if not np.isnan(sma200) and last > sma50 > sma200:
        trend = "Uptrend"
    elif not np.isnan(sma200) and last < sma50 < sma200:
        trend = "Downtrend"
    else:
        trend = "Sideways"

    return {
        "as_of": df.index[-1].strftime("%Y-%m-%d"),
        "close": r(last), "chg_1d_pct": r(chg1d), "chg_5d_pct": r(chg5d), "chg_1m_pct": r(chg1m),
        "sma20": r(sma20), "sma50": r(sma50), "sma200": r(sma200),
        "rsi14": r(rsi14, 1), "macd_hist": r(hist, 3), "atr14": r(atr),
        "vol_ratio": r(vol_ratio), "high_52w": r(hi52), "low_52w": r(lo52),
        "pct_from_52w_high": r((last / hi52 - 1) * 100),
        "support_20d": r(support), "resistance_20d": r(resistance),
        "trend": trend, "tech_score": r(score, 1),
        "ret_3m": r(ret_3m), "ret_6m": r(ret_6m), "ret_12m": r(ret_12m), "vol_1y": r(vol_1y),
        "mom_score": r(mom_score, 3),
        "closes_60d": [r(x) for x in c.tail(60).tolist()],
        # 60 daily candles: [date, open, high, low, close, volume, sma20, sma50, sma200, rsi14]
        "candles_60d": [[d.strftime("%Y-%m-%d"), r(o), r(hh), r(ll), r(cc), int(vv) if not math.isnan(vv) else None,
                         r(m20), r(m50), r(m200), r(rs, 1)]
                        for d, o, hh, ll, cc, vv, m20, m50, m200, rs in zip(
                            df.index[-60:], df["Open"].tail(60), h.tail(60), l.tail(60), c.tail(60),
                            v.tail(60).astype(float), c.rolling(20).mean().tail(60), c.rolling(50).mean().tail(60),
                            c.rolling(200).mean().tail(60), rsi(c).tail(60))],
    }


def download(tickers: list[str]) -> dict[str, pd.DataFrame]:
    out: dict[str, pd.DataFrame] = {}
    for i in range(0, len(tickers), 50):
        batch = tickers[i:i + 50]
        for attempt in range(3):
            try:
                raw = yf.download(batch, period="2y", interval="1d", group_by="ticker",
                                  auto_adjust=True, threads=True, progress=False)
                for t in batch:
                    try:
                        df = raw[t] if len(batch) > 1 else raw
                        if not df.dropna(how="all").empty:
                            out[t] = df
                    except KeyError:
                        pass
                break
            except Exception as e:  # noqa: BLE001
                print(f"batch {i} attempt {attempt + 1} failed: {e}", file=sys.stderr)
                time.sleep(10 * (attempt + 1))
        time.sleep(2)
    return out


def sectors(stocks: list[dict]) -> list[dict]:
    """Average moves and share of uptrends per NSE industry."""
    df = pd.DataFrame(stocks)
    out = []
    for ind, g in df.groupby("industry"):
        out.append({
            "industry": ind, "n": int(len(g)),
            "chg_1d": r(g["chg_1d_pct"].mean()), "chg_5d": r(g["chg_5d_pct"].mean()),
            "chg_1m": r(g["chg_1m_pct"].mean()),
            "up_pct": r((g["trend"] == "Uptrend").mean() * 100, 0),
            "avg_score": r(g["tech_score"].mean(), 1),
            "leaders": ", ".join(g.sort_values("chg_5d_pct", ascending=False)["symbol"].head(3)),
        })
    return sorted(out, key=lambda s: s["chg_5d"] or 0, reverse=True)


def market() -> dict:
    """Nifty 50 trend for the market filter, and its daily closes for benchmarks."""
    df = None
    for attempt in range(3):
        try:
            df = yf.download("^NSEI", period="2y", interval="1d", auto_adjust=True, progress=False)
            if df is not None and not df.empty:
                break
        except Exception as e:  # noqa: BLE001
            print(f"nifty attempt {attempt + 1}: {e}", file=sys.stderr)
        time.sleep(5)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    c = df["Close"].dropna()
    last, sma20, sma50, sma200 = c.iloc[-1], c.rolling(20).mean().iloc[-1], c.rolling(50).mean().iloc[-1], c.rolling(200).mean().iloc[-1]
    if last > sma50 and sma50 > sma200:
        regime, note = "On", "Nifty is above its 50-day average, which is above the 200-day: uptrend. Swing trades allowed."
    elif last < sma200 and last < sma50:
        regime, note = "Off", "Nifty is below its 50 and 200-day averages: downtrend. No new swing trades; keep to the core and the monthly portfolio."
    else:
        regime, note = "Caution", "Nifty is between its averages: mixed trend. Fewer, smaller swing trades; only the strongest setups."
    return {
        "generated_at": datetime.now(IST).isoformat(timespec="minutes"),
        "price_date": c.index[-1].strftime("%Y-%m-%d"),
        "nifty": {"close": r(last), "sma20": r(sma20), "sma50": r(sma50), "sma200": r(sma200),
                  "chg_1d": r((last / c.iloc[-2] - 1) * 100), "chg_5d": r((last / c.iloc[-6] - 1) * 100),
                  "chg_1m": r((last / c.iloc[-22] - 1) * 100), "regime": regime, "regime_note": note},
        "history": [[d.strftime("%Y-%m-%d"), r(v)] for d, v in c.tail(400).items()],
        "sma50_history": [[d.strftime("%Y-%m-%d"), r(v)] for d, v in c.rolling(50).mean().tail(120).items()],
        "sma200_history": [[d.strftime("%Y-%m-%d"), r(v)] for d, v in c.rolling(200).mean().tail(120).items()],
    }


def _date(v):
    """First date-like value from a yfinance calendar entry, as YYYY-MM-DD."""
    if v is None:
        return None
    if isinstance(v, (list, tuple)):
        v = v[0] if v else None
    try:
        return pd.Timestamp(v).strftime("%Y-%m-%d") if v is not None and not pd.isna(v) else None
    except Exception:  # noqa: BLE001
        return None


def events(symbols: list[str]) -> list[dict]:
    """Next results (earnings) date and ex-dividend date from Yahoo, best effort."""
    from concurrent.futures import ThreadPoolExecutor

    def one(sym):
        try:
            cal = yf.Ticker(f"{sym}.NS").calendar or {}
            if isinstance(cal, pd.DataFrame):
                cal = cal.iloc[:, 0].to_dict() if not cal.empty else {}
            return {"symbol": sym, "results_date": _date(cal.get("Earnings Date")),
                    "ex_dividend_date": _date(cal.get("Ex-Dividend Date")),
                    "dividend_date": _date(cal.get("Dividend Date"))}
        except Exception:  # noqa: BLE001
            return None

    with ThreadPoolExecutor(max_workers=6) as ex:
        rows = [x for x in ex.map(one, symbols) if x and (x["results_date"] or x["ex_dividend_date"])]
    return rows


def main() -> None:
    uni = fetch_universe()
    tickers = [f"{s}.NS" for s in uni["symbol"]]
    prices = download(tickers)
    stocks, failed = [], []
    for row in uni.itertuples(index=False):
        df = prices.get(f"{row.symbol}.NS")
        res = analyse(df) if df is not None else None
        if res is None:
            failed.append(row.symbol)
            continue
        stocks.append({"symbol": row.symbol, "name": row.name, "industry": row.industry,
                       "index": row.index, **res})
    stocks.sort(key=lambda s: (s["tech_score"] or 0), reverse=True)
    if len(stocks) < len(uni) * 0.5:
        sys.exit(f"Too many failures ({len(failed)}/{len(uni)}); keeping the previous file.")
    DATA.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({
        "generated_at": datetime.now(IST).isoformat(timespec="minutes"),
        "price_date": max(s["as_of"] for s in stocks),
        "source": "Yahoo Finance daily prices via yfinance; indicators computed by scripts/technicals.py",
        "count": len(stocks), "failed": failed,
        "score_rules": "0-10: above 200DMA +2, above 50DMA +1.5, above 20DMA +1, 50DMA>200DMA +1, "
                       "RSI 50-70 +2 / 40-50 +1 / >75 -1, MACD histogram>0 +1, "
                       "volume >=1.5x 20d avg on an up day +1, within 5% of 52w high +0.5",
        "stocks": stocks,
    }, indent=1))
    print(f"wrote {OUT} with {len(stocks)} stocks, {len(failed)} failed")
    try:
        MARKET_OUT.write_text(json.dumps(market(), indent=1))
        print(f"wrote {MARKET_OUT}")
    except Exception as e:  # noqa: BLE001
        print(f"market skipped: {e}", file=sys.stderr)
    stamp = {"generated_at": datetime.now(IST).isoformat(timespec="minutes"),
             "price_date": max(s["as_of"] for s in stocks)}
    SECTORS_OUT.write_text(json.dumps({**stamp, "sectors": sectors(stocks)}, indent=1))
    try:
        ev = events([s["symbol"] for s in stocks])
        EVENTS_OUT.write_text(json.dumps({**stamp, "source": "Yahoo Finance calendar (best effort)",
                                          "events": ev}, indent=1))
        print(f"wrote {EVENTS_OUT} with {len(ev)} stocks")
    except Exception as e:  # noqa: BLE001
        print(f"events skipped: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
