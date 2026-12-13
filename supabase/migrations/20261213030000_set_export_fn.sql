-- Atomically set one export's status on a version (parallel export jobs must not overwrite each other).
create or replace function public.cutroom_set_export(p_version uuid, p_key text, p_value jsonb)
returns jsonb language sql set search_path = '' as $$
  update public.versions
     set exports = coalesce(exports, '{}'::jsonb) || jsonb_build_object(p_key, p_value)
   where id = p_version
  returning exports;
$$;
revoke all on function public.cutroom_set_export(uuid, text, jsonb) from public, anon, authenticated;
grant execute on function public.cutroom_set_export(uuid, text, jsonb) to service_role;
