-- Run once in the Supabase SQL editor.

create table if not exists public.people (
  phone       text primary key,          -- E.164 for texters, "web-..." for browser tests
  event_link  text,
  intro       text,
  status      text not null default 'awaiting_intro',  -- awaiting_intro | joined
  source      text not null default 'sms',             -- sms | web
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

create table if not exists public.turns (
  id          bigint generated always as identity primary key,
  phone       text not null,
  direction   text not null,             -- in | out
  text        text not null,
  source      text not null default 'sms',
  created_at  timestamptz not null default now()
);
create index if not exists turns_created_at_idx on public.turns (created_at desc);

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

-- The app uses the service role key on the server only. Lock the tables down
-- so the public anon key cannot read phone numbers.
alter table public.people   enable row level security;
alter table public.turns    enable row level security;
alter table public.counters enable row level security;
revoke execute on function public.increment_visits() from public, anon, authenticated;
grant execute on function public.increment_visits() to service_role;
