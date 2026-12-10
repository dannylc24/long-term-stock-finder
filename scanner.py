from __future__ import annotations

import math
import time
import hashlib
from typing import Any

import pandas as pd
import requests
import yfinance as yf

NASDAQ_URL = "https://api.nasdaq.com/api/screener/stocks"
NASDAQ_SYMBOLS_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
OTHER_SYMBOLS_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"
FINNHUB_BASE = "https://finnhub.io/api/v1"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}


def _clean_symbol(value: str) -> str:
    return (value or "").strip().upper().replace(".", "-")


def _is_common_stock(symbol: str, name: str, is_etf: str = "N") -> bool:
    name_lower = (name or "").lower()
    excluded_terms = (
        "warrant", "right", "depositary share", "depositary receipt",
        "preferred stock", "preferred shares", "unit",
    )
    if not symbol or is_etf.strip().upper() == "Y":
        return False
    if any(term in name_lower for term in excluded_terms):
        return False
    if symbol.endswith(("-W", "-WS", "-U", "-R")):
        return False
    return True


def _symbols_from_nasdaq_trader(max_symbols: int | None = None) -> list[str]:
    symbols: list[str] = []
    seen: set[str] = set()
    sources = (
        (NASDAQ_SYMBOLS_URL, "Symbol", "Security Name", "ETF"),
        (OTHER_SYMBOLS_URL, "ACT Symbol", "Security Name", "ETF"),
    )
    for url, symbol_col, name_col, etf_col in sources:
        response = requests.get(url, headers=HEADERS, timeout=30)
        response.raise_for_status()
        lines = response.text.splitlines()
        if not lines:
            continue
        header = lines[0].split("|")
        try:
            symbol_idx = header.index(symbol_col)
            name_idx = header.index(name_col)
            etf_idx = header.index(etf_col)
            test_idx = header.index("Test Issue")
        except ValueError:
            continue
        for line in lines[1:]:
            if not line or line.startswith("File Creation Time"):
                continue
            columns = line.split("|")
            if max(symbol_idx, name_idx, etf_idx, test_idx) >= len(columns):
                continue
            symbol = _clean_symbol(columns[symbol_idx])
            name = columns[name_idx].strip()
            etf = columns[etf_idx].strip()
            if columns[test_idx].strip().upper() == "Y" or not _is_common_stock(symbol, name, etf):
                continue
            if symbol not in seen:
                seen.add(symbol)
                symbols.append(symbol)
                if max_symbols and len(symbols) >= max_symbols:
                    return symbols
    return symbols


def _symbols_from_nasdaq_screener(max_symbols: int | None = None) -> list[str]:
    """Read Nasdaq's paginated screener feed as one source of US-listed symbols."""
    symbols: list[str] = []
    seen: set[str] = set()
    offset = 0
    page_size = 500
    try:
        while True:
            params = {
                "tableonly": "true", "limit": str(page_size),
                "offset": str(offset), "exchange": "nasdaq|nyse|amex",
            }
            response = requests.get(NASDAQ_URL, params=params, headers=HEADERS, timeout=30)
            response.raise_for_status()
            payload = response.json()
            rows = (((payload or {}).get("data") or {}).get("table") or {}).get("rows") or []
            if not rows:
                break
            for row in rows:
                symbol = _clean_symbol(row.get("symbol", ""))
                name = row.get("name") or ""
                if _is_common_stock(symbol, name) and symbol not in seen:
                    seen.add(symbol)
                    symbols.append(symbol)
                    if max_symbols and len(symbols) >= max_symbols:
                        return symbols
            if len(rows) < page_size:
                break
            offset += page_size
            time.sleep(0.25)
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        # The Nasdaq Trader symbol directory below is an independent fallback.
        return symbols
    return symbols


def get_us_universe(max_symbols: int | None = None) -> list[str]:
    """
    Build a broad US-listed common-stock universe.
    Select stocks across the alphabet instead of starting with A tickers.
    """
    try:
        directory_symbols = _symbols_from_nasdaq_trader(max_symbols=None)
    except (requests.RequestException, ValueError, TypeError, IndexError):
        directory_symbols = []

    screener_symbols = _symbols_from_nasdaq_screener(max_symbols=None)

    symbols = []
    seen = set()

    for symbol in directory_symbols + screener_symbols:
        cleaned = _clean_symbol(symbol)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            symbols.append(cleaned)

    if not symbols:
        raise RuntimeError(
            "Could not retrieve US stock symbols from Nasdaq Trader or Nasdaq. "
            "Check the app's network access and try again later."
        )

    buckets = {letter: [] for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}
    other = []

    for symbol in symbols:
        first = symbol[0]
        if first in buckets:
            buckets[first].append(symbol)
        else:
            other.append(symbol)

    for letter in buckets:
        buckets[letter].sort(
            key=lambda item: hashlib.sha256(item.encode()).hexdigest()
        )

    other.sort(
        key=lambda item: hashlib.sha256(item.encode()).hexdigest()
    )

    ordered = []
    longest = max(len(items) for items in buckets.values())

    for index in range(longest):
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            if index < len(buckets[letter]):
                ordered.append(buckets[letter][index])

    ordered.extend(other)

    if max_symbols is not None and max_symbols > 0:
        return ordered[:max_symbols]

    return ordered


def _num(info: dict[str, Any], key: str) -> float | None:
    try:
        value = float(info.get(key))
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def _points(value: float | None, bands: list[tuple[float, int]]) -> int:
    if value is None:
        return 0
    for threshold, points in bands:
        if value >= threshold:
            return points
    return 0


def _build_record(symbol: str, info: dict[str, Any], diagnostics=None) -> dict[str, Any] | None:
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
        "Revenue growth": _points(revenue_growth, [(0.20, 12), (0.12, 10), (0.05, 7), (0, 3)]),
        "Earnings growth": _points(earnings_growth, [(0.20, 12), (0.12, 10), (0.05, 7), (0, 3)]),
        "Return on equity": _points(roe, [(0.20, 8), (0.15, 7), (0.10, 5), (0.05, 2)]),
        "Operating margin": _points(op_margin, [(0.20, 8), (0.15, 7), (0.10, 5), (0.05, 2)]),
        "Debt discipline": _points(None if debt_equity is None else -debt_equity,
                                   [(-30, 8), (-50, 6), (-100, 4), (-150, 2)]),
        "Free cash flow": 8 if fcf is not None and fcf > 0 else (2 if fcf == 0 else 0),
        "Forward P/E": _points(None if forward_pe is None or forward_pe <= 0 else -forward_pe,
                               [(-15, 7), (-22, 5), (-30, 3), (-40, 1)]),
        "PEG": _points(None if peg is None or peg <= 0 else -peg,
                       [(-1.0, 7), (-1.5, 5), (-2.0, 3), (-3.0, 1)]),
        "Market cap": 5 if market_cap and market_cap >= 10e9 else (
            3 if market_cap and market_cap >= 2e9 else (1 if market_cap and market_cap >= 300e6 else 0)),
        "Dividend quality": 0,
    }
    if dividend_yield is not None and dividend_yield > 0:
        if payout is not None and 0 <= payout <= 0.75:
            parts["Dividend quality"] = 10 if dividend_yield <= 0.06 else 7
        elif payout is not None and payout <= 1.0:
            parts["Dividend quality"] = 5
        else:
            parts["Dividend quality"] = 2
    else:
        parts["Dividend quality"] = 5

    score = round(sum(parts.values()) / 85 * 100, 1)
    fields = [revenue_growth, earnings_growth, roe, op_margin, debt_equity, fcf, forward_pe, peg, market_cap]
    coverage = sum(v is not None for v in fields)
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


def _finnhub_get(session: requests.Session, endpoint: str, symbol: str, api_key: str) -> dict[str, Any]:
    # Finnhub's free tier limits requests per minute across endpoints.
    # Pace EACH request (not merely each ticker), because one ticker uses
    # both stock/metric and stock/profile2.
    min_interval = 1.15
    last_request = getattr(session, "_finnhub_last_request", 0.0)
    wait = min_interval - (time.monotonic() - last_request)
    if wait > 0:
        time.sleep(wait)

    url = f"{FINNHUB_BASE}/{endpoint}"
    params = {"symbol": symbol, "metric": "all", "token": api_key}
    for attempt in range(3):
        session._finnhub_last_request = time.monotonic()
        response = session.get(url, params=params, timeout=25)
        if response.status_code == 401:
            raise RuntimeError("Finnhub rejected the API key (HTTP 401). Check the key and try again.")
        if response.status_code == 429:
            if attempt == 2:
                raise RuntimeError(
                    "Finnhub rate limit reached (HTTP 429) after retries. "
                    "Wait before scanning again or use a smaller scan."
                )
            retry_after = response.headers.get("Retry-After")
            try:
                delay = max(5.0, float(retry_after)) if retry_after else (10.0 * (attempt + 1))
            except (TypeError, ValueError):
                delay = 10.0 * (attempt + 1)
            time.sleep(min(delay, 60.0))
            continue
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise RuntimeError("Finnhub returned an unexpected response.")
        return data
    raise RuntimeError("Finnhub request failed after retries.")


def _finnhub_record(symbol: str, session: requests.Session, api_key: str) -> dict[str, Any] | None:
    # Basic Financials supplies most screening metrics in one request.
    metric_data = _finnhub_get(session, "stock/metric", symbol, api_key)
    profile_data = _finnhub_get(session, "stock/profile2", symbol, api_key)
    metric = metric_data.get("metric") or {}

    def first(*keys):
        for key in keys:
            value = _num(metric, key)
            if value is not None:
                return value
        return None

    def percent_ratio(value):
        return value / 100.0 if value is not None and abs(value) > 1 else value

    info = {
        "shortName": profile_data.get("name") or symbol,
        "sector": profile_data.get("finnhubIndustry") or "Unknown",
        "industry": profile_data.get("finnhubIndustry") or "Unknown",
        "revenueGrowth": percent_ratio(first("revenueGrowthTTMYoy", "revenueGrowth5Y")),
        "earningsGrowth": percent_ratio(first("epsGrowthTTMYoy", "epsGrowth5Y")),
        "returnOnEquity": percent_ratio(first("roeTTM", "roeAnnual")),
        "operatingMargins": percent_ratio(first("operatingMarginTTM", "operatingMarginAnnual")),
        "debtToEquity": first("totalDebt/totalEquity", "totalDebtToEquity"),
        "freeCashflow": first("freeCashFlowTTM", "freeCashFlowAnnual"),
        "forwardPE": first("forwardPE", "peTTM", "peNormalizedAnnual"),
        "pegRatio": first("pegTTM", "pegRatio"),
        "dividendYield": percent_ratio(first("dividendYieldIndicatedAnnual", "dividendYieldTTM")),
        "payoutRatio": percent_ratio(first("payoutRatioTTM", "payoutRatioAnnual")),
        # Finnhub reports market capitalization in millions of USD.
        "marketCap": (_num(profile_data, "marketCapitalization") or 0) * 1_000_000,
    }
    return _build_record(symbol, info)


def analyze_stock(symbol: str, diagnostics=None, provider: str = "Yahoo Finance",
                  api_key: str = "", session: requests.Session | None = None):
    try:
        if provider == "Finnhub":
            if not api_key:
                raise RuntimeError("Enter a Finnhub API key in the sidebar to use the alternative fundamentals feed.")
            return _finnhub_record(symbol, session or requests.Session(), api_key)
        info = yf.Ticker(symbol).get_info()
        if not info or info.get("quoteType") not in (None, "EQUITY"):
            return None
        return _build_record(symbol, info)
    except Exception as exc:
        if diagnostics is not None:
            errors = diagnostics.setdefault("errors", [])
            message = f"{symbol}: {type(exc).__name__}: {exc}"
            if len(errors) < 8 and message not in errors:
                errors.append(message)
            error_text = str(exc)
            if "HTTP 401" in error_text or "HTTP 429" in error_text:
                diagnostics["fatal_error"] = error_text
        return None


def scan_market(max_symbols: int | None = None, pause: float = 0.15,
                progress_callback=None, diagnostics=None,
                provider: str = "Yahoo Finance", api_key: str = "") -> tuple[pd.DataFrame, int]:
    symbols = get_us_universe(max_symbols=max_symbols)
    rows = []
    if diagnostics is not None:
        diagnostics.setdefault("errors", [])
    session = requests.Session() if provider == "Finnhub" else None
    attempted = 0
    for i, symbol in enumerate(symbols, start=1):
        attempted = i
        result = analyze_stock(symbol, diagnostics, provider, api_key, session)
        if result:
            rows.append(result)
        # Keep a lightweight snapshot so the Streamlit dashboard can show
        # qualifying companies before the full universe scan has completed.
        if diagnostics is not None and (i % 5 == 0 or i == len(symbols) or result):
            diagnostics["partial_rows"] = rows.copy()
        if progress_callback is not None:
            progress_callback(i, len(symbols), symbol, len(rows))
        if diagnostics is not None and diagnostics.get("fatal_error"):
            break
        if pause:
            time.sleep(max(0.0, float(pause)))
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(["Score", "Coverage"], ascending=False).reset_index(drop=True)
    if diagnostics is not None:
        diagnostics["successful"] = len(rows)
        diagnostics["attempted"] = attempted
    return df, len(symbols)
