# Long-Term Stock Finder v2.0

A research-only US stock screener for growth + dividend investors, with a Streamlit dashboard, valuation fields, CSV export, and a historical momentum-proxy backtest.

## Important limitations

- The Nasdaq screener endpoint is a broad US-listed symbol discovery source, but it may paginate, rate-limit, or change. A scan of 1,000+ symbols can take a long time. The dashboard reports discovered symbols and analyzed companies separately.
- Yahoo Finance data is third-party data, may be delayed, incomplete, revised, or unavailable. This is not an institutional-grade data feed.
- Scores are heuristic screening signals, not forecasts, buy recommendations, or probabilities of success.
- The historical backtest is a **momentum proxy** on the tickers selected today. It is not a historical fundamental-ranking backtest; it has survivorship/selection bias. A valid point-in-time fundamental backtest needs historical constituents and archived financial statements.
- Backtest uses adjusted prices when available, but omits taxes, slippage, transaction costs, and delisting returns.
- No broker connection or automatic trading is included.

## Run locally

1. Install Python 3.10 or newer.
2. In a terminal, enter:
   ```bash
   pip install -r requirements.txt
   ```
3. Start the dashboard:
   ```bash
   streamlit run app.py
   ```
4. Open the local URL shown by Streamlit.

## Run on an iPhone

Use a cloud Python environment such as GitHub Codespaces or another hosted Python service. Google Colab is useful for running notebooks, but it is not a persistent Streamlit hosting service by itself. Keep API/data credentials private; this project does not require broker credentials.

## Daily scanning

The app supports a daily scan whenever it is running. To run it automatically every day, deploy it to an always-on host or schedule a daily job that runs `scanner.py` and saves the CSV. A phone app being closed will not run a background scan.

## Score categories

The score combines revenue growth, earnings growth, return on equity, operating margin, debt discipline, free cash flow, forward P/E, PEG, market capitalization, and dividend sustainability. Missing fields receive no points, and a minimum coverage threshold is required.
