from __future__ import annotations

import math
import time
from typing import Any

import pandas as pd
import requests
import yfinance as yf

NASDAQ_URL = "https://api.nasdaq.com/api/screener/stocks"
NASDAQ_SYMBOLS_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
OTHER_SYMBOLS_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}


def _clean_symbol(value: str) -> str:
    """Normalize exchange symbols for Yahoo Finance."""
    symbol = (value or "").strip().upper()
    # Yahoo Finance uses a dash for share classes (for example, BRK-B).
    return symbol.replace(".", "-")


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
    # Avoid test issues and nonstandard symbol suffixes.
    if symbol.endswith(("-W", "-WS", "-U", "-R")):
        return False
    return True


def _symbols_from_nasdaq_trader(max_symbols: int | None = None) -> list[str]:
    """Fallback universe built from Nasdaq Trader's official symbol files."""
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
            raw_symbol = columns[symbol_idx].strip()
            name = columns[name_idx].strip()
            etf = columns[etf_idx].strip()
            test_issue = columns[test_idx].strip().upper()
            symbol = _clean_symbol(raw_symbol)
            if test_issue == "Y" or not _is_common_stock(symbol, name, etf):
                continue
            if symbol not in seen:
                seen.add(symbol)
                symbols.append(symbol)
                if max_symbols and len(symbols) >= max_symbols:
                    return symbols
    return symbols


def get_us_universe(max_symbols: int | None = None) -> list[str]:
    """Get US-listed common-stock symbols, with an official-file fallback.

    Nasdaq's screener endpoint can temporarily return an empty table or change
    its response. In that case, use Nasdaq Trader's published symbol directories.
    """
    symbols: list[str] = []
    offset = 0
    page_size = 500
    try:
        while True:
            params = {
                "tableonly": "true",
                "limit": str(page_size),
                "offset": str(offset),
                "exchange": "nasdaq|nyse|amex",
            }
            response = requests.get(
                NASDAQ_URL, params=params, headers=HEADERS, timeout=30
            )
            response.raise_for_status()
            payload = response.json()
            rows = (((payload or {}).get("data") or {}).get("table") or {}).get("rows") or []
            if not rows:
                break

            for row in rows:
                symbol = _clean_symbol(row.get("symbol", ""))
                name = row.get("name") or ""
                if _is_common_stock(symbol, name):
                    if symbol not in symbols:
                        symbols.append(symbol)
                        if max_symbols and len(symbols) >= max_symbols:
                            return symbols
            if len(rows) < page_size:
                break
            offset += page_size
            time.sleep(0.25)
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        # Try the exchange-published symbol directory below.
        symbols = []

    if symbols:
        return symbols[:max_symbols] if max_symbols else symbols

    fallback_symbols = _symbols_from_nasdaq_trader(max_symbols=max_symbols)
    if fallback_symbols:
        return fallback_symbols

    raise RuntimeError(
        "Could not retrieve the US stock ticker list from Nasdaq or Nasdaq Trader. "
        "Please try again later; the data provider may be temporarily unavailable."
    )


def _num(info: dict[str, Any], key: str) -> float | None:
    value = info.get(key)
    try:
        value = float(value)
        if math.isfinite(value):
            return value
    except (TypeError, ValueError):
        pass
    return None


def _points(value: float | None, bands: list[tuple[float, int]], missing=None) -> int:
    if value is None:
        return 0
    for threshold, points in bands:
        if value >= threshold:
            return points
    return 0


def analyze_stock(symbol: str, diagnostics: dict[str, Any] | None = None) -> dict[str, Any] | None:
    try:
        info = yf.Ticker(symbol).get_info()
        if not info or info.get("quoteType") not in (None, "EQUITY"):
            return None

        # Growth and quality: each component has a defined maximum.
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
            "Debt discipline": _points(
                None if debt_equity is None else -debt_equity,
                [(-30, 8), (-50, 6), (-100, 4), (-150, 2)]
            ),
            "Free cash flow": 8 if fcf is not None and fcf > 0 else (2 if fcf == 0 else 0),
            "Forward P/E": _points(
                None if forward_pe is None or forward_pe <= 0 else -forward_pe,
                [(-15, 7), (-22, 5), (-30, 3), (-40, 1)]
            ),
            "PEG": _points(
                None if peg is None or peg <= 0 else -peg,
                [(-1.0, 7), (-1.5, 5), (-2.0, 3), (-3.0, 1)]
            ),
            "Market cap": 5 if market_cap and market_cap >= 10e9 else (
                3 if market_cap and market_cap >= 2e9 else (
                    1 if market_cap and market_cap >= 300e6 else 0
                )
            ),
            "Dividend quality": 0,
        }

        # Dividend points reward sustainable yield but do not punish companies
        # that reinvest all earnings. The dividend category is 10 points max.
        if dividend_yield is not None and dividend_yield > 0:
            if payout is not None and 0 <= payout <= 0.75:
                parts["Dividend quality"] = 10 if dividend_yield <= 0.06 else 7
            elif payout is not None and payout <= 1.0:
                parts["Dividend quality"] = 5
            else:
                parts["Dividend quality"] = 2
        else:
            parts["Dividend quality"] = 5  # growth companies may retain earnings

        # Available score is out of 85? Weights above total 85; scale to 100.
        raw_score = sum(parts.values())
        score = round(raw_score / 85 * 100, 1)

        fields = [
            revenue_growth, earnings_growth, roe, op_margin, debt_equity,
            fcf, forward_pe, peg, market_cap
        ]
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
    except Exception as exc:
        if diagnostics is not None:
            errors = diagnostics.setdefault("errors", [])
            message = f"{symbol}: {type(exc).__name__}: {exc}"
            if len(errors) < 8 and message not in errors:
                errors.append(message)
        return None


def scan_market(
    max_symbols: int | None = None,
    pause: float = 0.15,
    progress_callback=None,
    diagnostics: dict[str, Any] | None = None,
) -> tuple[pd.DataFrame, int]:
    """Scan the requested universe and report progress/errors to the dashboard."""
    symbols = get_us_universe(max_symbols=max_symbols)
    rows = []
    if diagnostics is not None:
        diagnostics.setdefault("errors", [])
    for i, symbol in enumerate(symbols, start=1):
        result = analyze_stock(symbol, diagnostics=diagnostics)
        if result:
            rows.append(result)
        if progress_callback is not None:
            progress_callback(i, len(symbols), symbol, len(rows))
        if pause:
            time.sleep(max(0.0, float(pause)))
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(["Score", "Coverage"], ascending=False).reset_index(drop=True)
    if diagnostics is not None:
        diagnostics["successful"] = len(rows)
        diagnostics["attempted"] = len(symbols)
    return df, len(symbols)
