-- Run this once in Supabase SQL Editor.
-- The worker writes with the service-role key. The Streamlit app only needs
-- read access to display the latest scan status.

create table if not exists public.scan_jobs (
    scan_id uuid primary key,
    status text not null default 'queued'
        check (status in ('queued', 'running', 'completed', 'failed')),
    provider text not null,
    requested_symbols integer not null,
    checked_symbols integer not null default 0,
    total_symbols integer not null default 0,
    usable_companies integer not null default 0,
    current_ticker text,
    started_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    finished_at timestamptz,
    error text
);

create index if not exists scan_jobs_started_at_idx
    on public.scan_jobs (started_at desc);

alter table public.scan_jobs enable row level security;

drop policy if exists "Public can read scan job status" on public.scan_jobs;
create policy "Public can read scan job status"
    on public.scan_jobs
    for select
    to anon, authenticated
    using (true);
