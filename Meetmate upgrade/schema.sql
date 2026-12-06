-- Run this entire script in Supabase Dashboard -> SQL Editor.
create extension if not exists pgcrypto;

create table if not exists public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  full_name text not null default '',
  created_at timestamptz not null default now()
);

create table if not exists public.meetings (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  title text not null,
  participants text not null default '',
  source text not null default 'Transcript',
  transcript text not null default '',
  summary text not null default '',
  decisions jsonb not null default '[]'::jsonb,
  insights jsonb not null default '[]'::jsonb,
  risks jsonb not null default '[]'::jsonb,
  sentiment text not null default 'Not assessed',
  ai_generated boolean not null default false,
  audio_path text,
  status text not null default 'Ready',
  created_at timestamptz not null default now()
);

create table if not exists public.tasks (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  meeting_id uuid not null references public.meetings(id) on delete cascade,
  title text not null,
  assignee text not null default '',
  due_date date,
  status text not null default 'To do' check (status in ('To do','In progress','Done')),
  created_at timestamptz not null default now()
);

create index if not exists meetings_user_created_idx on public.meetings(user_id, created_at desc);
create index if not exists tasks_user_status_idx on public.tasks(user_id, status);
create index if not exists tasks_meeting_idx on public.tasks(meeting_id);

alter table public.profiles enable row level security;
alter table public.meetings enable row level security;
alter table public.tasks enable row level security;

drop policy if exists "Users can view own profile" on public.profiles;
create policy "Users can view own profile" on public.profiles for select to authenticated using (auth.uid() = id);
drop policy if exists "Users can insert own profile" on public.profiles;
create policy "Users can insert own profile" on public.profiles for insert to authenticated with check (auth.uid() = id);
drop policy if exists "Users can update own profile" on public.profiles;
create policy "Users can update own profile" on public.profiles for update to authenticated using (auth.uid() = id) with check (auth.uid() = id);

drop policy if exists "Users manage own meetings" on public.meetings;
create policy "Users manage own meetings" on public.meetings for all to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
drop policy if exists "Users manage own tasks" on public.tasks;
create policy "Users manage own tasks" on public.tasks for all to authenticated
using (auth.uid() = user_id and exists (select 1 from public.meetings m where m.id = tasks.meeting_id and m.user_id = auth.uid()))
with check (auth.uid() = user_id and exists (select 1 from public.meetings m where m.id = tasks.meeting_id and m.user_id = auth.uid()));

-- Create a PRIVATE storage bucket. Audio object names begin with the authenticated user's UUID.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('meeting-audio', 'meeting-audio', false, 26214400,
  array['audio/mpeg','audio/wav','audio/x-wav','audio/mp4','audio/ogg','audio/webm','video/webm'])
on conflict (id) do update set public = false, file_size_limit = 26214400;

drop policy if exists "Users upload own meeting audio" on storage.objects;
create policy "Users upload own meeting audio" on storage.objects for insert to authenticated
with check (bucket_id = 'meeting-audio' and (storage.foldername(name))[1] = auth.uid()::text);
drop policy if exists "Users read own meeting audio" on storage.objects;
create policy "Users read own meeting audio" on storage.objects for select to authenticated
using (bucket_id = 'meeting-audio' and (storage.foldername(name))[1] = auth.uid()::text);
drop policy if exists "Users delete own meeting audio" on storage.objects;
create policy "Users delete own meeting audio" on storage.objects for delete to authenticated
using (bucket_id = 'meeting-audio' and (storage.foldername(name))[1] = auth.uid()::text);

-- Create profile rows when a user signs up.
create or replace function public.handle_new_user()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  insert into public.profiles (id, full_name)
  values (new.id, coalesce(new.raw_user_meta_data ->> 'full_name', ''))
  on conflict (id) do nothing;
  return new;
end;
$$;
drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created after insert on auth.users
for each row execute procedure public.handle_new_user();
