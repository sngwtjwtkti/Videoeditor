-- Cutroom V2: exports per version, public share links, webhooks, brand kit, saved styles, image assets.
alter table public.versions add column if not exists exports jsonb not null default '{}'::jsonb;
alter table public.versions add column if not exists share_token text unique;
alter table public.versions add column if not exists label text;
alter table public.projects add column if not exists webhook_url text;
alter table public.versions drop constraint if exists versions_created_by_check;
alter table public.versions add constraint versions_created_by_check
  check (created_by in ('system','chat','manual','api','restore','variation','style','mcp'));
alter table public.assets drop constraint if exists assets_kind_check;
alter table public.assets add constraint assets_kind_check check (kind in ('clip','logo','music','image'));

create table if not exists public.brand_kits (
  name text primary key,
  data jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);
create table if not exists public.styles (
  name text primary key,
  data jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);
alter table public.brand_kits enable row level security;
alter table public.styles enable row level security;
create index if not exists versions_share_idx on public.versions(share_token) where share_token is not null;
