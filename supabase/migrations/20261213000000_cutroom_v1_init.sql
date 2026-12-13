-- Cutroom V1: projects, uploaded assets, versions (one EDL each) and chat messages.
-- Already applied to the "Videoeditor" Supabase project (kdbxufkjhhoytunutesk).
create table if not exists public.projects (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid references auth.users(id) on delete cascade,
  title text not null default 'Untitled video',
  status text not null default 'uploading' check (status in ('uploading','processing','ready','error')),
  progress real not null default 0,
  error text,
  duration real,
  current_version_id uuid,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.assets (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id) on delete cascade,
  kind text not null check (kind in ('clip','logo','music')),
  filename text not null,
  storage_path text not null,
  position int not null default 0,
  created_at timestamptz not null default now()
);

create table if not exists public.versions (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id) on delete cascade,
  number int not null,
  edl jsonb not null,
  summary text,
  created_by text not null default 'chat' check (created_by in ('system','chat','manual','api','restore')),
  status text not null default 'queued' check (status in ('queued','rendering','done','error')),
  progress real not null default 0,
  error text,
  video_path text,
  poster_path text,
  srt_path text,
  vtt_path text,
  duration real,
  created_at timestamptz not null default now(),
  unique (project_id, number)
);

create table if not exists public.messages (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id) on delete cascade,
  role text not null check (role in ('user','assistant')),
  content text not null,
  version_id uuid references public.versions(id) on delete set null,
  brain text,
  created_at timestamptz not null default now()
);

alter table public.projects
  add constraint projects_current_version_fk foreign key (current_version_id)
  references public.versions(id) on delete set null;

create index if not exists assets_project_idx on public.assets(project_id, kind, position);
create index if not exists versions_project_idx on public.versions(project_id, number desc);
create index if not exists messages_project_idx on public.messages(project_id, created_at);
create index if not exists projects_owner_idx on public.projects(owner_id, created_at desc);

create or replace function public.touch_updated_at() returns trigger
language plpgsql set search_path = '' as $$
begin new.updated_at = now(); return new; end $$;
drop trigger if exists projects_touch on public.projects;
create trigger projects_touch before update on public.projects
  for each row execute function public.touch_updated_at();

-- Row level security: the server uses the service role. Signed-in users may read their own projects.
alter table public.projects enable row level security;
alter table public.assets enable row level security;
alter table public.versions enable row level security;
alter table public.messages enable row level security;

create policy "owners read projects" on public.projects for select to authenticated
  using (owner_id = (select auth.uid()));
create policy "owners read assets" on public.assets for select to authenticated
  using (exists (select 1 from public.projects p where p.id = project_id and p.owner_id = (select auth.uid())));
create policy "owners read versions" on public.versions for select to authenticated
  using (exists (select 1 from public.projects p where p.id = project_id and p.owner_id = (select auth.uid())));
create policy "owners read messages" on public.messages for select to authenticated
  using (exists (select 1 from public.projects p where p.id = project_id and p.owner_id = (select auth.uid())));

-- private bucket for uploads and renders
insert into storage.buckets (id, name, public, file_size_limit)
values ('media', 'media', false, 2147483648)
on conflict (id) do nothing;
