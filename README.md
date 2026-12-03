# stock-technicals

Free daily technical scan of quality NSE stocks (Nifty 100 + Nifty Midcap 150), run by GitHub Actions.

- **When:** weekdays at about 5:17 PM IST (after close) and 7:13 AM IST (backup). GitHub may start scheduled runs a few minutes late. Run it any time from the Actions tab with "Run workflow".
- **What:** ~1 year of daily prices from Yahoo Finance (yfinance), then 20/50/200-day averages, RSI(14), MACD histogram, ATR(14), volume vs 20-day average, 52-week high/low, 20-day support/resistance, trend label and a 0–10 technical score.
- **Output:** `data/technicals.json` (all stocks, best score first) and `data/universe.csv` (cached index lists).
- **Read-only:** no broker login, no keys, no orders.

The morning watchlist agent reads `data/technicals.json` and drops stocks whose chart is weak. Not investment advice.
