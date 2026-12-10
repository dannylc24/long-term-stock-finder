from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import requests

from scanner import scan_market

SUPABASE_URL = os.environ["SUPABASE_URL"].rstrip("/")
SUPABASE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
SUPABASE_TABLE = "stock_results"
JOBS_TABLE = "scan_jobs"
SCAN_ID = os.environ["SCAN_ID"]
PROVIDER = os.environ.get("PROVIDER", "Finnhub")
MAX_SYMBOLS = int(os.environ.get("SCAN_SIZE", "1000"))
PAUSE = float(os.environ.get("SCAN_PAUSE", "0"))
FINNHUB_API_KEY = os.environ.get("FINNHUB_API_KEY", "")
SCANNED_AT = datetime.now(timezone.utc).isoformat()

BASE_HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
}


def supabase_request(method: str, table: str, *, params=None, payload=None, prefer=None):
    headers = dict(BASE_HEADERS)
    if prefer:
        headers["Prefer"] = prefer
    response = requests.request(
        method,
        f"{SUPABASE_URL}/rest/v1/{table}",
        headers=headers,
        params=params,
        json=payload,
        timeout=60,
    )
    if not response.ok:
        raise RuntimeError(
            f"Supabase {method} {table} failed: HTTP {response.status_code}: "
            f"{response.text[:700]}"
        )
    return response


def update_job(**fields):
    fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    supabase_request(
        "PATCH",
        JOBS_TABLE,
        params={"scan_id": f"eq.{SCAN_ID}"},
        payload=fields,
        prefer="return=minimal",
    )


def create_job():
    now = datetime.now(timezone.utc).isoformat()
    row = {
        "scan_id": SCAN_ID,
        "status": "running",
        "provider": PROVIDER,
        "requested_symbols": MAX_SYMBOLS,
        "checked_symbols": 0,
        "total_symbols": 0,
        "usable_companies": 0,
        "current_ticker": None,
        "started_at": now,
        "updated_at": now,
        "finished_at": None,
        "error": None,
    }
    supabase_request(
        "POST",
        JOBS_TABLE,
        params={"on_conflict": "scan_id"},
        payload=row,
        prefer="resolution=merge-duplicates,return=minimal",
    )


def persist_new_rows(rows: list[dict[str, Any]], saved_tickers: set[str]):
    new_records = []
    for row in rows:
        ticker = str(row.get("Ticker", "")).strip().upper()
        if not ticker or ticker in saved_tickers:
            continue
        result = json.loads(pd.Series(row).to_json())
        new_records.append({
            "Ticker": ticker,
            "Result": result,
            "scan_id": SCAN_ID,
            "scanned_at": SCANNED_AT,
        })
        saved_tickers.add(ticker)

    for start in range(0, len(new_records), 500):
        supabase_request(
            "POST",
            SUPABASE_TABLE,
            payload=new_records[start:start + 500],
            prefer="return=minimal",
        )


def main():
    if PROVIDER == "Finnhub" and not FINNHUB_API_KEY:
        raise RuntimeError(
            "FINNHUB_API_KEY is missing from GitHub Actions repository secrets."
        )

    create_job()
    diagnostics: dict[str, Any] = {"errors": []}
    saved_tickers: set[str] = set()
    last_status_update = 0

    def progress_callback(done, total, symbol, usable):
        nonlocal last_status_update
        partial_rows = diagnostics.get("partial_rows", [])
        # Save qualifying rows in small batches. This does not depend on the
        # Streamlit browser remaining connected.
        if done % 25 == 0 or done == total:
            persist_new_rows(partial_rows, saved_tickers)
            update_job(
                checked_symbols=done,
                total_symbols=total,
                usable_companies=usable,
                current_ticker=symbol,
            )
            last_status_update = done

    try:
        frame, discovered_count = scan_market(
            max_symbols=MAX_SYMBOLS,
            pause=PAUSE,
            progress_callback=progress_callback,
            diagnostics=diagnostics,
            provider=PROVIDER,
            api_key=FINNHUB_API_KEY,
        )

        # Flush every remaining qualifying row, including a final partial batch.
        final_rows = frame.to_dict(orient="records") if not frame.empty else []
        persist_new_rows(final_rows, saved_tickers)

        attempted = int(diagnostics.get("attempted", discovered_count))
        fatal_error = diagnostics.get("fatal_error")
        final_status = "failed" if fatal_error else "completed"
        update_job(
            status=final_status,
            checked_symbols=attempted,
            total_symbols=discovered_count,
            usable_companies=len(frame),
            current_ticker=None,
            finished_at=datetime.now(timezone.utc).isoformat(),
            error=str(fatal_error) if fatal_error else None,
        )
        if fatal_error:
            raise RuntimeError(str(fatal_error))
        print(
            f"Scan completed: checked {attempted}/{discovered_count}; "
            f"saved {len(frame)} qualifying companies."
        )
    except Exception as exc:
        try:
            update_job(
                status="failed",
                finished_at=datetime.now(timezone.utc).isoformat(),
                error=str(exc)[:2000],
            )
        except Exception as update_exc:
            print(f"Could not update failed job status: {update_exc}")
        raise


if __name__ == "__main__":
    main()
