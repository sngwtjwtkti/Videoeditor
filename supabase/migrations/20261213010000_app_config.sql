-- Server-side settings (e.g. the access key that locks the app). Only the service role can read it.
-- Applied to the Videoeditor project. The access key row is inserted directly, never committed here.
create table if not exists public.app_config (
  key text primary key,
  value text not null,
  updated_at timestamptz not null default now()
);
alter table public.app_config enable row level security;
-- no policies: anon/authenticated users can never read it
