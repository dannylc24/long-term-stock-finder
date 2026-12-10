from __future__ import annotations

from datetime import date, datetime, timezone
import io
import json
import os
import time
import uuid
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st
import requests
import yfinance as yf

from scanner import scan_market

# Keep the latest scan on the app server so it can be restored after a
# Streamlit rerun or a browser reconnect (session_state alone is temporary).
DATA_DIR = Path(__file__).resolve().parent
RESULTS_FILE = DATA_DIR / "last_scan_results.csv"
META_FILE = DATA_DIR / "last_scan_metadata.json"
SUPABASE_TABLE = "stock_results"


def get_supabase_config():
    """Read Supabase credentials from Streamlit Secrets or environment variables."""
    try:
        url = st.secrets.get("SUPABASE_URL", os.getenv("SUPABASE_URL", ""))
        key = (
            st.secrets.get("SUPABASE_PUBLISHABLE_KEY", "")
            or st.secrets.get("SUPABASE_KEY", "")
            or os.getenv("SUPABASE_PUBLISHABLE_KEY", "")
            or os.getenv("SUPABASE_KEY", "")
        )
    except Exception:
        url = os.getenv("SUPABASE_URL", "")
        key = os.getenv("SUPABASE_KEY", "")
    return str(url).rstrip("/"), str(key)


def supabase_headers(key: str, prefer: str | None = None) -> dict:
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    return headers


def save_supabase_results(frame: pd.DataFrame, count: int, scanned_at: str) -> str:
    """Append one complete scan to Supabase; each scan gets its own scan_id."""
    url, key = get_supabase_config()
    if not url or not key:
        raise RuntimeError("Supabase credentials are not configured. Add SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY to Streamlit Secrets (or SUPABASE_KEY).")
    if "Ticker" not in frame.columns:
        raise ValueError("The scan results do not contain a Ticker column.")

    scan_id = str(uuid.uuid4())
    saved_at = datetime.now(timezone.utc).isoformat()
    records = []
    for _, row in frame.iterrows():
        ticker = str(row.get("Ticker", "")).strip().upper()
        if not ticker:
            continue
        result = json.loads(pd.Series(row.to_dict()).to_json())
        records.append({
            "Ticker": ticker,
            "Result": result,
            "scan_id": scan_id,
            "scanned_at": saved_at,
        })

    if not records:
        raise ValueError("There are no ticker rows to save to Supabase.")

    endpoint = f"{url}/rest/v1/{SUPABASE_TABLE}"
    headers = supabase_headers(key, "return=minimal")
    try:
        for start in range(0, len(records), 500):
            response = requests.post(
                endpoint,
                headers=headers,
                json=records[start:start + 500],
                timeout=45,
            )
            if not response.ok:
                raise RuntimeError(f"Supabase returned HTTP {response.status_code}: {response.text[:700]}")
    except Exception:
        # Remove an incomplete scan so it cannot be mistaken for a complete one.
        try:
            requests.delete(
                endpoint,
                headers=supabase_headers(key, "return=minimal"),
                params={"scan_id": f"eq.{scan_id}"},
                timeout=30,
            )
        except Exception:
            pass
        raise
    return scan_id


def load_supabase_results():
    """Restore all rows belonging to the newest saved scan, if configured."""
    url, key = get_supabase_config()
    if not url or not key:
        return None
    endpoint = f"{url}/rest/v1/{SUPABASE_TABLE}"
    headers = supabase_headers(key)
    latest = requests.get(
        endpoint, headers=headers,
        params={"select": "scan_id,scanned_at", "order": "scanned_at.desc", "limit": "1"},
        timeout=30,
    )
    if not latest.ok:
        raise RuntimeError(f"Supabase read failed (HTTP {latest.status_code}): {latest.text[:500]}")
    latest_rows = latest.json()
    if not latest_rows:
        return None
    scan_id = latest_rows[0].get("scan_id")
    if not scan_id:
        return None
    response = requests.get(
        endpoint, headers=headers,
        params={
            "select": "Ticker,Result,scan_id,scanned_at",
            "scan_id": f"eq.{scan_id}",
            "order": "Ticker.asc",
            "limit": "10000",
        },
        timeout=45,
    )
    if not response.ok:
        raise RuntimeError(f"Supabase results read failed (HTTP {response.status_code}): {response.text[:500]}")
    rows = response.json()
    if not rows:
        return None
    restored = []
    for item in rows:
        result = item.get("Result") or {}
        if isinstance(result, dict):
            result.setdefault("Ticker", item.get("Ticker", ""))
            restored.append(result)
    if not restored:
        return None
    frame = pd.DataFrame(restored)
    timestamp = rows[0].get("scanned_at") or ""
    return frame, len(frame), timestamp


def save_scan_results(frame: pd.DataFrame, count: int, scanned_at: str) -> None:
    temp_csv = RESULTS_FILE.with_suffix(".csv.tmp")
    temp_meta = META_FILE.with_suffix(".json.tmp")
    frame.to_csv(temp_csv, index=False)
    temp_csv.replace(RESULTS_FILE)
    temp_meta.write_text(json.dumps({"universe_count": int(count), "scan_time": scanned_at}), encoding="utf-8")
    temp_meta.replace(META_FILE)


def load_scan_results():
    # Supabase is the durable source of truth; keep the local CSV as a fallback.
    try:
        remote = load_supabase_results()
        if remote is not None:
            return remote
    except Exception as exc:
        st.warning(f"Could not restore results from Supabase; trying the app's local backup instead: {exc}")
    if not RESULTS_FILE.exists():
        return pd.DataFrame(), 0, None
    try:
        saved = pd.read_csv(RESULTS_FILE)
        metadata = json.loads(META_FILE.read_text(encoding="utf-8")) if META_FILE.exists() else {}
        return saved, int(metadata.get("universe_count", 0)), metadata.get("scan_time")
    except Exception:
        return pd.DataFrame(), 0, None


st.set_page_config(page_title="Long-Term Stock Finder v2", page_icon="📈", layout="wide")
st.title("📈 Long-Term Stock Finder v2.0")
st.caption("Growth + dividend research | High-risk tolerance | 20-year horizon | US-listed stocks")

with st.sidebar:
    st.header("Scanner settings")
    universe_limit = st.selectbox(
        "Scan size",
        [250, 500, 1000, 2500, 5000],
        index=2,
        help="The scanner merges Nasdaq Trader symbol directories with Nasdaq screener results. Larger scans take longer."
    )
    provider = st.selectbox("Fundamentals data provider", ["Finnhub", "Yahoo Finance"], index=0,
                            help="Finnhub is the alternative to Yahoo's currently failing fundamentals endpoint.")
    finnhub_key = st.text_input(
        "Finnhub API key",
        value=os.getenv("FINNHUB_API_KEY", ""),
        type="password",
        help="Create a free API key at finnhub.io, then paste it here. You can also add FINNHUB_API_KEY to Streamlit Secrets."
    ) if provider == "Finnhub" else ""
    default_pause = 0.0 if provider == "Finnhub" else 0.3
    pause = st.slider("Pause between stock requests (seconds)", 0.0, 3.0, default_pause, 0.1)
    st.caption("The scanner now combines two official US ticker sources. Finnhub requests are paced individually to reduce rate limits; 1,000+ stocks can take a long time on a free plan. Daily scans must be started manually or scheduled; the phone dashboard does not run continuously.")

if "rankings" not in st.session_state:
    saved_df, saved_count, saved_time = load_scan_results()
    st.session_state.rankings = saved_df
    st.session_state.universe_count = saved_count
    st.session_state.scan_time = saved_time

c1, c2 = st.columns([1, 3])
with c1:
    if st.button("🔄 Scan US stocks", type="primary", use_container_width=True):
        with st.spinner("Discovering symbols and retrieving company fundamentals. Large scans can take a while..."):
            try:
                if provider == "Finnhub" and not finnhub_key.strip():
                    st.error("Enter your Finnhub API key in the sidebar before starting the scan.")
                    st.stop()
                progress = st.progress(0, text="Starting stock scan...")
                status = st.empty()
                live_results = st.empty()
                diagnostics = {}
                def update_progress(done, total, symbol, usable):
                    fraction = done / total if total else 0
                    progress.progress(fraction, text=f"Checked {done:,}/{total:,} symbols")
                    status.caption(f"Latest: {symbol} · Usable companies: {usable:,}")
                    partial_rows = diagnostics.get("partial_rows", [])
                    if partial_rows and (done % 5 == 0 or done == total):
                        live_df = pd.DataFrame(partial_rows)
                        live_results.caption(f"Live results: {len(live_df):,} qualifying companies found so far")
                        live_results.dataframe(
                            live_df.drop(columns=["Component Scores"], errors="ignore").head(25),
                            use_container_width=True,
                            hide_index=True,
                        )
                        # Save a checkpoint during the scan too, so a dropped
                        # browser connection does not discard all completed rows.
                        if done % 5 == 0 or done == total or diagnostics.get("fatal_error"):
                            checkpoint_time = time.strftime("%Y-%m-%d %H:%M:%S")
                            try:
                                save_scan_results(live_df, done, checkpoint_time)
                                # Mirror the checkpoint into session state as well,
                                # so Streamlit reruns keep the newest partial results.
                                st.session_state.rankings = live_df
                                st.session_state.universe_count = done
                                st.session_state.scan_time = checkpoint_time
                            except Exception as checkpoint_exc:
                                # A checkpoint write must never abort the scan or
                                # erase the live results from the current run.
                                diagnostics["checkpoint_save_error"] = str(checkpoint_exc)
                df, count = scan_market(
                    max_symbols=int(universe_limit),
                    pause=float(pause),
                    progress_callback=update_progress,
                    diagnostics=diagnostics,
                    provider=provider,
                    api_key=finnhub_key,
                )
                # Prefer the completed dataframe, but fall back to the live
                # checkpoint if the scanner stopped before returning rows.
                partial_rows = diagnostics.get("partial_rows", [])
                if df.empty and partial_rows:
                    df = pd.DataFrame(partial_rows)
                    if "Score" in df.columns:
                        df = df.sort_values(["Score", "Coverage"], ascending=False).reset_index(drop=True)
                    st.warning("The scan ended before its final result was returned. Keeping the stocks collected during the scan.")

                scan_timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
                if not df.empty:
                    st.session_state.rankings = df
                    st.session_state.universe_count = count
                    st.session_state.scan_time = scan_timestamp
                    try:
                        save_scan_results(df, count, scan_timestamp)
                        try:
                            scan_id = save_supabase_results(df, count, scan_timestamp)
                            st.success(f"Saved {len(df):,} stocks to Supabase. Scan ID: {scan_id[:8]}…")
                        except Exception as db_exc:
                            st.warning(f"The scan is saved in the app's local backup, but Supabase could not save it: {db_exc}")
                    except Exception as save_exc:
                        # Keep results in session even if the server filesystem
                        # rejects a write; never clear the visible table.
                        st.warning(f"Stocks are still displayed for this session, but the local backup could not be saved: {save_exc}")
                        try:
                            scan_id = save_supabase_results(df, count, scan_timestamp)
                            st.success(f"Saved {len(df):,} stocks to Supabase. Scan ID: {scan_id[:8]}…")
                        except Exception as db_exc:
                            st.error(f"Supabase backup also failed: {db_exc}")
                elif not st.session_state.rankings.empty:
                    st.warning("This scan returned no usable rows. Your previous saved stock results have been kept; they were not overwritten.")
                else:
                    st.warning("No usable stock records were returned. No new results were saved.")
                if diagnostics.get("checkpoint_save_error"):
                    st.warning(f"A mid-scan checkpoint could not be saved: {diagnostics['checkpoint_save_error']}")
                progress.empty()
                status.empty()
                if diagnostics.get("fatal_error"):
                    st.error(f"Scan stopped early: {diagnostics['fatal_error']}")
                else:
                    st.success(f"Scan finished: {count:,} symbols discovered; {len(df):,} companies had usable fundamentals.")
                if diagnostics.get("errors"):
                    with st.expander("See sample data-request errors"):
                        st.code("\n".join(diagnostics["errors"]))
                if df.empty and not diagnostics.get("partial_rows"):
                    if provider == "Finnhub":
                        st.info("Check the Finnhub API key and sample errors. HTTP 429 means Finnhub temporarily limited requests. The scanner spaces individual Finnhub calls and retries a limited number of times; wait before retrying, and use a smaller scan if needed.")
                    else:
                        st.info("Yahoo Finance may be rejecting fundamentals requests. Switch to Finnhub and enter your Finnhub API key if Yahoo returns HTTP 401 / Invalid Crumb.")
            except Exception as exc:
                st.error(f"Scan failed: {exc}")
with c2:
    st.info("Scores are screening signals, not personalized investment advice or automatic buy recommendations.")

df = st.session_state.rankings
if not df.empty:
    st.caption("Saved scan results restored from the app server.")
    st.caption(f"Last scan: {st.session_state.scan_time} | Symbols discovered: {st.session_state.universe_count:,} | Companies with usable data: {len(df):,}")
    a, b, c, d = st.columns(4)
    a.metric("Stocks analyzed", f"{len(df):,}")
    b.metric("Excellent candidates", int((df["Score"] >= 85).sum()))
    c.metric("Strong candidates", int(((df["Score"] >= 75) & (df["Score"] < 85)).sum()))
    d.metric("Average score", f"{df['Score'].mean():.1f}/100")

    st.subheader("Ranked stock candidates")
    min_score = st.slider("Minimum score", 0, 100, 0, key="minimum_score_v2")
    sector_options = ["All"] + sorted(df["Sector"].dropna().unique().tolist())
    sector = st.selectbox("Sector", sector_options)
    filtered = df[df["Score"] >= min_score].copy()
    if sector != "All":
        filtered = filtered[filtered["Sector"] == sector]
    # Always keep the scan results visible. If the chosen filters remove every
    # row, explain why and show the unfiltered results rather than a blank table.
    if filtered.empty:
        st.warning(
            f"No stocks match the current filters (minimum score {min_score}, sector: {sector}). "
            "Showing all scanned stocks below. Lower the score filter or choose All sectors."
        )
        display_df = df
    else:
        st.caption(f"Showing {len(filtered):,} of {len(df):,} scanned stocks.")
        display_df = filtered

    st.dataframe(
        display_df.drop(columns=["Component Scores"], errors="ignore"),
        use_container_width=True,
        hide_index=True,
        column_config={
            "Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%.1f"),
            "Revenue Growth": st.column_config.NumberColumn(format="%.1%"),
            "Earnings Growth": st.column_config.NumberColumn(format="%.1%"),
            "ROE": st.column_config.NumberColumn(format="%.1%"),
            "Operating Margin": st.column_config.NumberColumn(format="%.1%"),
            "Dividend Yield": st.column_config.NumberColumn(format="%.2%"),
            "Payout Ratio": st.column_config.NumberColumn(format="%.1%"),
            "Market Cap": st.column_config.NumberColumn(format="$%.0f"),
            "Free Cash Flow": st.column_config.NumberColumn(format="$%.0f"),
        }
    )
    st.download_button(
        "Download rankings CSV",
        display_df.to_csv(index=False).encode("utf-8"),
        file_name="long_term_stock_rankings.csv",
        mime="text/csv"
    )

    st.subheader("Valuation research")
    selected = st.selectbox("Choose a stock to inspect", display_df["Ticker"].tolist())
    row = df[df["Ticker"] == selected].iloc[0]
    v1, v2, v3, v4 = st.columns(4)
    v1.metric("Screen score", f"{row['Score']:.1f}/100")
    v2.metric("Forward P/E", "N/A" if pd.isna(row["Forward P/E"]) else f"{row['Forward P/E']:.1f}x")
    v3.metric("PEG", "N/A" if pd.isna(row["PEG"]) else f"{row['PEG']:.2f}")
    v4.metric("Dividend yield", "N/A" if pd.isna(row["Dividend Yield"]) else f"{row['Dividend Yield']:.2%}")
    st.write(f"**{row['Company']}** · {row['Sector']} · {row['Industry']}")
    st.caption("A low P/E or PEG is not automatically cheap: compare peers, growth durability, accounting quality, and normalized earnings. Negative or missing earnings can make multiples misleading.")

    st.subheader("Historical strategy-proxy backtest")
    st.warning("This is a price-history proxy using the selected current-day candidates, not a point-in-time backtest of historical fundamentals. It has survivorship and selection bias and should not be interpreted as proof of future returns.")
    default_tickers = df.head(20)["Ticker"].tolist()
    tickers_text = st.text_input("Tickers to backtest (comma-separated)", ",".join(default_tickers))
    years = st.selectbox("Lookback period", [5, 10, 20], index=2)
    if st.button("Run proxy backtest"):
        tickers = list(dict.fromkeys([x.strip().upper() for x in tickers_text.split(",") if x.strip()]))[:50]
        if len(tickers) < 2:
            st.error("Enter at least two valid tickers.")
        else:
            with st.spinner("Downloading adjusted historical prices..."):
                end = pd.Timestamp.today().normalize()
                start = end - pd.DateOffset(years=int(years))
                prices = yf.download(tickers, start=start, end=end, auto_adjust=True, progress=False)["Close"]
                if isinstance(prices, pd.Series):
                    prices = prices.to_frame()
                prices = prices.dropna(axis=1, how="all").ffill().dropna()
            if prices.shape[1] < 2 or len(prices) < 260:
                st.error("Not enough overlapping history for a useful backtest.")
            else:
                # Monthly rebalance. At each month-end, rank on trailing
                # 12-month momentum ending at the prior month-end; hold top 5.
                monthly = prices.resample("ME").last().dropna(how="all")
                monthly_returns = monthly.pct_change()
                momentum = monthly.pct_change(12).shift(1)
                weights = pd.DataFrame(0.0, index=monthly.index, columns=monthly.columns)
                for idx in range(13, len(monthly)):
                    ranks = momentum.iloc[idx].dropna().sort_values(ascending=False)
                    chosen = ranks.head(5).index
                    if len(chosen):
                        weights.loc[monthly.index[idx], chosen] = 1.0 / len(chosen)
                # weights set at month-end apply to next month's return
                strategy_returns = (weights.shift(1) * monthly_returns).sum(axis=1).dropna()
                benchmark_ticker = "SPY"
                benchmark = yf.download(benchmark_ticker, start=start, end=end, auto_adjust=True, progress=False)["Close"]
                if isinstance(benchmark, pd.DataFrame):
                    benchmark = benchmark.iloc[:, 0]
                benchmark_monthly = benchmark.resample("ME").last().pct_change().reindex(strategy_returns.index).fillna(0)
                if len(strategy_returns) > 0:
                    strat_curve = (1 + strategy_returns).cumprod()
                    bench_curve = (1 + benchmark_monthly).cumprod()
                    years_actual = len(strategy_returns) / 12
                    cagr = strat_curve.iloc[-1] ** (1 / years_actual) - 1 if years_actual > 0 else np.nan
                    vol = strategy_returns.std() * np.sqrt(12)
                    sharpe = (strategy_returns.mean() / strategy_returns.std() * np.sqrt(12)) if strategy_returns.std() else np.nan
                    drawdown = (strat_curve / strat_curve.cummax() - 1).min()
                    total_return = strat_curve.iloc[-1] - 1
                    bench_return = bench_curve.iloc[-1] - 1
                    m1, m2, m3, m4 = st.columns(4)
                    m1.metric("Proxy total return", f"{total_return:.1%}")
                    m2.metric("Annualized return", f"{cagr:.1%}")
                    m3.metric("Annualized volatility", f"{vol:.1%}")
                    m4.metric("Max drawdown", f"{drawdown:.1%}")
                    curve = pd.DataFrame({"Momentum proxy": strat_curve, "SPY benchmark": bench_curve})
                    st.plotly_chart(px.line(curve, title="Growth of $1 (adjusted-price proxy)"), use_container_width=True)
                    st.write(f"**Sharpe ratio (risk-free rate assumed 0):** {sharpe:.2f} · **SPY total return over matching dates:** {bench_return:.1%}")
                    st.caption("Backtest excludes taxes, slippage, commissions, and delisting returns. Dividend-adjusted prices are used where supplied by Yahoo Finance. Results depend heavily on the selected tickers and date range.")
else:
    st.info("Run a scan to populate rankings, valuation research, downloads, and the backtest.")
    st.markdown("""
    **Score interpretation**
    - 85–100: excellent research candidate
    - 75–84: strong research candidate
    - 60–74: watchlist
    - Below 60: lower priority

    A missing data field receives no points; coverage is displayed so incomplete records are visible.
    """)
