# BACKGROUND SCAN APP PATCH
#
# A) Add this helper code after get_supabase_config()/supabase_headers().
# B) Replace the current synchronous `if st.button("🔄 Scan US stocks"...):`
#    block with the short trigger block below.
# C) Add the status display snippet below near the top of the dashboard.
#
# The background worker uses GitHub Actions secrets for SUPABASE_SERVICE_ROLE_KEY
# and FINNHUB_API_KEY. Do NOT put the service-role key in Streamlit Secrets.

def start_github_background_scan(scan_id: str, scan_size: int, provider: str, pause: float):
    """Dispatch the repository's stock-scan.yml GitHub Actions workflow."""
    try:
        token = str(st.secrets.get("GITHUB_ACTIONS_TOKEN", os.getenv("GITHUB_ACTIONS_TOKEN", "")))
        repository = str(
            st.secrets.get(
                "GITHUB_REPOSITORY",
                os.getenv("GITHUB_REPOSITORY", "dannylc24/long-term-stock-finder"),
            )
        )
    except Exception:
        token = os.getenv("GITHUB_ACTIONS_TOKEN", "")
        repository = os.getenv("GITHUB_REPOSITORY", "dannylc24/long-term-stock-finder")

    if not token:
        raise RuntimeError(
            "Add GITHUB_ACTIONS_TOKEN to Streamlit Secrets. It needs Actions: write "
            "permission for this repository."
        )

    endpoint = (
        f"https://api.github.com/repos/{repository}/actions/workflows/"
        "stock-scan.yml/dispatches"
    )
    response = requests.post(
        endpoint,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        json={
            "ref": "main",
            "inputs": {
                "scan_id": scan_id,
                "scan_size": str(scan_size),
                "provider": provider,
                "pause": str(pause),
            },
        },
        timeout=30,
    )
    if response.status_code != 204:
        raise RuntimeError(
            f"GitHub could not start the background scan "
            f"(HTTP {response.status_code}): {response.text[:600]}"
        )


def load_latest_scan_job():
    url, key = get_supabase_config()
    if not url or not key:
        return None
    response = requests.get(
        f"{url}/rest/v1/scan_jobs",
        headers=supabase_headers(key),
        params={
            "select": "scan_id,status,provider,requested_symbols,checked_symbols,"
                      "total_symbols,usable_companies,current_ticker,started_at,"
                      "updated_at,finished_at,error",
            "order": "started_at.desc",
            "limit": "1",
        },
        timeout=20,
    )
    if not response.ok:
        raise RuntimeError(
            f"Could not read scan status (HTTP {response.status_code}): "
            f"{response.text[:400]}"
        )
    rows = response.json()
    return rows[0] if rows else None


# REPLACEMENT FOR THE CURRENT SYNCHRONOUS SCAN BUTTON BLOCK:
with c1:
    if st.button("🚀 Start background scan", type="primary", use_container_width=True):
        if provider == "Finnhub":
            st.info(
                "The background worker reads FINNHUB_API_KEY from GitHub Actions "
                "repository secrets. Make sure it is configured there."
            )
        try:
            new_scan_id = str(uuid.uuid4())
            start_github_background_scan(
                scan_id=new_scan_id,
                scan_size=int(universe_limit),
                provider=provider,
                pause=float(pause),
            )
            st.success(
                f"Background scan submitted. Scan ID: {new_scan_id[:8]}… "
                "It will continue on GitHub even if you leave this page."
            )
            st.caption("Use Refresh in your browser to check the latest saved progress.")
        except Exception as exc:
            st.error(f"Could not start the background scan: {exc}")


# STATUS DISPLAY SNIPPET: place after the sidebar/settings section and before
# the rankings table. Refresh the page to get the newest progress.
try:
    latest_job = load_latest_scan_job()
    if latest_job:
        st.subheader("Background scan status")
        status = latest_job.get("status", "unknown").upper()
        checked = int(latest_job.get("checked_symbols") or 0)
        total = int(latest_job.get("total_symbols") or latest_job.get("requested_symbols") or 0)
        usable = int(latest_job.get("usable_companies") or 0)
        st.write(
            f"**{status}** · {checked:,} symbols checked"
            + (f" of {total:,}" if total else "")
            + f" · {usable:,} qualifying companies"
        )
        if total:
            st.progress(min(1.0, checked / total))
        if latest_job.get("current_ticker"):
            st.caption(f"Currently checking: {latest_job['current_ticker']}")
        if latest_job.get("error"):
            st.warning(f"Worker message: {latest_job['error']}")
except Exception as status_exc:
    st.caption(f"Background scan status is temporarily unavailable: {status_exc}")


# IMPORTANT:
# Remove the old `scan_market(...)` call from app.py. Only scan_worker.py should
# call scan_market after this change. Keep the existing result display and
# valuation/backtest sections unchanged.
