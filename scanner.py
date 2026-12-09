from __future__ import annotations

import math
import time
from typing import Any

import pandas as pd
import requests
import yfinance as yf

NASDAQ_URL = "https://api.nasdaq.com/api/screener/stocks"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}


def get_us_universe(max_symbols: int | None = None) -> list[str]:
    """Return common-stock symbols from Nasdaq's US stock screener."""
    symbols: list[str] = []
    seen: set[str] = set()
    offset = 0
    page_size = 500
    session = requests.Session()

    while True:
        params = {
            "tableonly": "true",
            "limit": str(page_size),
            "offset": str(offset),
            "exchange": "nasdaq|nyse|amex",
        }
        response = session.get(
            NASDAQ_URL, params=params, headers=HEADERS, timeout=30
        )
        response.raise_for_status()
        payload = response.json()

        data = payload.get("data") or {}
        table = data.get("table") or {}
        rows = table.get("rows") or []

        if not rows:
            # Do not silently report a successful scan of zero securities.
            if offset == 0:
                message = payload.get("message") or payload.get("status") or "No stock rows returned"
                raise RuntimeError(f"Nasdaq returned no stock symbols. Response: {message}")
            break

        for row in rows:
            symbol = str(row.get("symbol") or "").strip().upper()
            name = str(row.get("name") or "").lower()
            if not symbol:
                continue

            # Remove common non-operating-security listings and ETFs/funds.
            excluded_terms = ("warrant", "right", "unit", " etf", " fund", "depositary")
            if any(term in name for term in excluded_terms):
                continue
            if any(char in symbol for char in (" ", "/", "^")):
                continue

            if symbol not in seen:
                seen.add(symbol)
                symbols.append(symbol)
                if max_symbols is not None and max_symbols > 0 and len(symbols) >= max_symbols:
                    return symbols

        if len(rows) < page_size:
            break

        offset += page_size
        time.sleep(0.35)

    if not symbols:
        raise RuntimeError("The stock-universe request completed, but no usable ticker symbols were found.")
    return symbols


def _num(info: dict[str, Any], key: str) -> float | None:
    value = info.get(key)
    try:
        value = float(value)
        if math.isfinite(value):
            return value
    except (TypeError, ValueError):
        pass
    return None


def _growth_points(value: float | None, bands: list[tuple[float, int]]) -> int:
    if value is None:
        return 0
    for threshold, points in bands:
        if value >= threshold:
            return points
    return 0


def _lower_is_better_points(value: float | None, bands: list[tuple[float, int]]) -> int:
    """Score metrics where a smaller positive value is better."""
    if value is None or value < 0:
        return 0
    for ceiling, points in bands:
        if value <= ceiling:
            return points
    return 0


def _debt_points(debt_equity: float | None) -> int:
    """Yahoo's debtToEquity is generally expressed as a percentage."""
    if debt_equity is None:
        return 0
    if debt_equity <= 0:
        return 8
    if debt_equity <= 30:
        return 8
    if debt_equity <= 50:
        return 6
    if debt_equity <= 100:
        return 4
    if debt_equity <= 150:
        return 2
    return 0


def analyze_stock(symbol: str) -> dict[str, Any] | None:
    try:
        info = yf.Ticker(symbol).get_info()
        if not info or info.get("quoteType") not in (None, "EQUITY"):
            return None

        revenue_growth = _num(info, "revenueGrowth")
        earnings_growth = _num(info, "earningsGrowth")
        roe = _num(info, "returnOnEquity")
        op_margin = _num(info, "operatingMargins")
        debt_equity = _num(info, "debtToEquity")
        fcf = _num(info, "freeCashflow")
        forward_pe = _num(info, "forwardPE")
        peg = _num(info, "pegRatio")
        dividend_yield = _num(info, "dividendYield")
        payout = _num(info, "payoutRatio")
        market_cap = _num(info, "marketCap")

        parts = {
            "Revenue growth": _growth_points(
                revenue_growth, [(0.20, 12), (0.12, 10), (0.05, 7), (0, 3)]
            ),
            "Earnings growth": _growth_points(
                earnings_growth, [(0.20, 12), (0.12, 10), (0.05, 7), (0, 3)]
            ),
            "Return on equity": _growth_points(
                roe, [(0.20, 8), (0.15, 7), (0.10, 5), (0.05, 2)]
            ),
            "Operating margin": _growth_points(
                op_margin, [(0.20, 8), (0.15, 7), (0.10, 5), (0.05, 2)]
            ),
            "Debt discipline": _debt_points(debt_equity),
            "Free cash flow": 8 if fcf is not None and fcf > 0 else (2 if fcf == 0 else 0),
            "Forward P/E": _lower_is_better_points(
                forward_pe, [(15, 7), (22, 5), (30, 3), (40, 1)]
            ),
            "PEG": _lower_is_better_points(
                peg, [(1.0, 7), (1.5, 5), (2.0, 3), (3.0, 1)]
            ),
            "Market cap": 5 if market_cap is not None and market_cap >= 10e9 else (
                3 if market_cap is not None and market_cap >= 2e9 else (
                    1 if market_cap is not None and market_cap >= 300e6 else 0
                )
            ),
            "Dividend quality": 0,
        }

        # Reward sustainable dividends, while allowing growth companies to reinvest.
        if dividend_yield is not None and dividend_yield > 0:
            if payout is not None and 0 <= payout <= 0.75:
                parts["Dividend quality"] = 10 if dividend_yield <= 0.06 else 7
            elif payout is not None and payout <= 1.0:
                parts["Dividend quality"] = 5
            else:
                parts["Dividend quality"] = 2
        else:
            parts["Dividend quality"] = 5

        # The component maximums total 85; normalize the result to 100.
        raw_score = sum(parts.values())
        score = round(raw_score / 85 * 100, 1)

        coverage_fields = [
            revenue_growth, earnings_growth, roe, op_margin, debt_equity,
            fcf, forward_pe, peg, market_cap
        ]
        coverage = sum(value is not None for value in coverage_fields)
        if coverage < 5:
            return None

        return {
            "Ticker": symbol,
            "Company": info.get("shortName") or info.get("longName") or symbol,
            "Sector": info.get("sector") or "Unknown",
            "Industry": info.get("industry") or "Unknown",
            "Score": score,
            "Coverage": coverage,
            "Revenue Growth": revenue_growth,
            "Earnings Growth": earnings_growth,
            "ROE": roe,
            "Operating Margin": op_margin,
            "Debt/Equity": debt_equity,
            "Free Cash Flow": fcf,
            "Forward P/E": forward_pe,
            "PEG": peg,
            "Dividend Yield": dividend_yield,
            "Payout Ratio": payout,
            "Market Cap": market_cap,
            "Component Scores": str(parts),
        }
    except Exception:
        # Individual Yahoo Finance failures should not stop the full scan.
        return None


def scan_market(
    max_symbols: int | None = None, pause: float = 0.35
) -> tuple[pd.DataFrame, int]:
    """Scan the selected universe; returns (ranked_results, symbols_attempted)."""
    symbols = get_us_universe(max_symbols=max_symbols)
    rows: list[dict[str, Any]] = []
    failed_or_unavailable = 0

    for symbol in symbols:
        result = analyze_stock(symbol)
        if result is not None:
            rows.append(result)
        else:
            failed_or_unavailable += 1
        if pause:
            time.sleep(pause)

    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(
            ["Score", "Coverage"], ascending=False
        ).reset_index(drop=True)

    # Optional diagnostics for the app or developer without changing the
    # original two-value return format used by app.py.
    df.attrs["symbols_attempted"] = len(symbols)
    df.attrs["results_returned"] = len(rows)
    df.attrs["failed_or_unavailable"] = failed_or_unavailable
    return df, len(symbols)
