-- Fast draft previews: each version gets a quick low-res preview before its full render.
-- 'draft'      = the preview is ready, the full render is running
-- 'superseded' = a newer edit arrived, so the full render was dropped; the preview stays
-- ('preview' is kept from an earlier experiment so no existing row can break)
alter table public.versions add column if not exists draft_video_path text;
alter table public.versions add column if not exists draft_poster_path text;
alter table public.versions drop constraint if exists versions_status_check;
alter table public.versions add constraint versions_status_check
  check (status in ('queued','rendering','draft','preview','done','error','superseded'));
