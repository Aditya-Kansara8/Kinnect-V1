-- Run in the Supabase SQL editor. Safe to re-run: it also upgrades a v1 database.

create extension if not exists vector;

-- people --------------------------------------------------------------------
create table if not exists public.people (
  phone       text primary key,          -- E.164 for texters, "web-..." for browser tests
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

alter table public.people add column if not exists id            uuid not null default gen_random_uuid();
alter table public.people add column if not exists source        text not null default 'sms';     -- sms | web
alter table public.people add column if not exists step          text;   -- event | role | interests | wants | ready (null = greet again)
alter table public.people add column if not exists event_key     text;   -- normalised: luma:<slug>, url:<host/path>, name:<words>
alter table public.people add column if not exists event_label   text;   -- what we show back, e.g. lu.ma/abc
alter table public.people add column if not exists event_link    text;
alter table public.people add column if not exists what_they_do  text;
alter table public.people add column if not exists interests_raw text;
alter table public.people add column if not exists wants_raw     text;
alter table public.people add column if not exists role          text;
alter table public.people add column if not exists tags          text[] not null default '{}';
alter table public.people add column if not exists wants_roles   text[] not null default '{}';
alter table public.people add column if not exists profile_text  text;
-- Must equal EMBED_DIM (default 1536). Changing it means re-embedding everyone.
alter table public.people add column if not exists embedding     vector(1536);

-- v1 columns, no longer written. Kept so existing data is not lost.
alter table public.people add column if not exists intro  text;
alter table public.people add column if not exists status text;
alter table public.people alter column status drop not null;
alter table public.people alter column status drop default;

create unique index if not exists people_id_key on public.people (id);
create index if not exists people_event_idx on public.people (event_key, source, step);
create index if not exists people_embedding_idx on public.people
  using hnsw (embedding vector_cosine_ops);

-- turns (message log) ---------------------------------------------------------
create table if not exists public.turns (
  id          bigint generated always as identity primary key,
  phone       text not null,
  direction   text not null,             -- in | out
  text        text not null,
  source      text not null default 'sms',
  created_at  timestamptz not null default now()
);
create index if not exists turns_created_at_idx on public.turns (created_at desc);

-- visit counter ---------------------------------------------------------------
create table if not exists public.counters (
  name   text primary key,
  value  bigint not null default 0
);

create or replace function public.increment_visits()
returns bigint
language sql
as $$
  insert into public.counters (name, value) values ('visits', 1)
  on conflict (name) do update set value = public.counters.value + 1
  returning value;
$$;

-- match_people ----------------------------------------------------------------
-- Closest finished profiles at the same event, by cosine similarity.
-- Browser-test profiles only match other browser tests, and texters only texters.
-- The server then re-ranks with role fit and tag overlap.
create or replace function public.match_people(person_id uuid, event text, match_limit int default 50)
returns table (
  id            uuid,
  role          text,
  tags          text[],
  wants_roles   text[],
  what_they_do  text,
  interests_raw text,
  similarity    double precision
)
language sql
stable
as $$
  select
    p.id,
    p.role,
    p.tags,
    p.wants_roles,
    p.what_they_do,
    p.interests_raw,
    coalesce(1 - (p.embedding <=> me.embedding), 0)::double precision as similarity
  from public.people me
  join public.people p
    on p.event_key = match_people.event
   and p.source = me.source
   and p.step = 'ready'
   and p.id <> me.id
  where me.id = match_people.person_id
  order by p.embedding <=> me.embedding asc nulls last
  limit greatest(1, least(coalesce(match_limit, 50), 500));
$$;

-- Lock it down: the app uses the service role key on the server only, and the
-- public anon key must not read phone numbers or call these functions.
alter table public.people   enable row level security;
alter table public.turns    enable row level security;
alter table public.counters enable row level security;
revoke execute on function public.increment_visits() from public, anon, authenticated;
grant execute on function public.increment_visits() to service_role;
revoke execute on function public.match_people(uuid, text, int) from public, anon, authenticated;
grant execute on function public.match_people(uuid, text, int) to service_role;
