# Long-Term Stock Finder — background scan setup

This package moves the long-running scan out of the Streamlit browser session.
The dashboard dispatches a GitHub Actions workflow; the worker scans and writes
progress/results directly to Supabase.

## Files to add to the GitHub repository

1. `scan_worker.py` at the repository root.
2. `.github/workflows/stock-scan.yml`.
3. Run `supabase_scan_jobs.sql` once in Supabase SQL Editor.
4. Apply the changes in `app_background_patch.py` to the existing `app.py`.

Keep your existing `scanner.py` and `requirements.txt`.

## GitHub repository secrets

In GitHub, open the repository → Settings → Secrets and variables → Actions,
then add:

- `SUPABASE_URL`: your Supabase project URL.
- `SUPABASE_SERVICE_ROLE_KEY`: the Supabase service-role key. Keep it secret.
- `FINNHUB_API_KEY`: your Finnhub API key (needed when provider is Finnhub).

Do not put the service-role key in Streamlit Secrets or client-side code.

## Streamlit app secrets

Add:

- `GITHUB_ACTIONS_TOKEN`: a GitHub fine-grained personal access token scoped
  to this repository with Actions: Read and write permission.
- `GITHUB_REPOSITORY`: `dannylc24/long-term-stock-finder`

The app uses this token only to dispatch the workflow.

## Supabase

Run `supabase_scan_jobs.sql` once. The app's existing `stock_results` table
must remain available with the columns used by the current app:
`Ticker`, `Result`, `scan_id`, and `scanned_at`.

The worker uses the service-role key to insert result rows and update scan_jobs.
The Streamlit app uses its existing Supabase key to read scan status and results.
Your existing `stock_results` RLS policy must continue to permit the app to read
saved rows.

## Important behavior

- The scan continues on GitHub-hosted compute after the phone browser is closed.
- Results are inserted into `stock_results` in batches as the scan progresses.
- `scan_jobs` tracks running/completed/failed state and progress.
- Refresh the dashboard to read the latest status.
- GitHub Actions has a six-hour job timeout in this workflow.
- Finnhub credentials must be configured as a GitHub Actions secret; the
  password field in the old Streamlit sidebar is not forwarded to GitHub.

## Before deploying

The `stock_results` table schema and RLS policies are not included in the code
provided in chat, so verify that the existing table accepts the current app's
insert/select operations. Do not delete or recreate that table.
