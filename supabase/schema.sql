-- Run in the Supabase SQL editor. Safe to re-run: it also upgrades a v1 database.

create extension if not exists vector;

-- people --------------------------------------------------------------------
create table if not exists public.people (
  phone       text primary key,          -- E.164 for texters, "web-..." for browser tests
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);

alter table public.people add column if not exists id            uuid not null default gen_random_uuid();
alter table public.people add column if not exists name          text;   -- as they typed it; bots are "Bot 1"...
alter table public.people add column if not exists title         text;   -- current title, e.g. ML Engineer
alter table public.people add column if not exists company       text;
alter table public.people add column if not exists match_everyone boolean not null default false;  -- demo bots Bot1-Bot3
alter table public.people add column if not exists asking        text;   -- name | title | company while updating an older profile
alter table public.people add column if not exists source        text not null default 'sms';     -- sms | web
alter table public.people add column if not exists step          text;   -- event | name | title | company | interests | wants | ready | waiting (null = greet again)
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
-- Closest finished profiles ("ready" or "waiting") at the same event, by cosine
-- similarity. Texters and browser testers share one pool: everyone at the event
-- matches everyone else there. Demo bots (match_everyone) match everyone, at every
-- event. The server then re-ranks with role fit and tag overlap.
-- Dropped first because the returned columns change between versions.
drop function if exists public.match_people(uuid, text, int);
create function public.match_people(person_id uuid, event text, match_limit int default 50)
returns table (
  id            uuid,
  phone         text,
  step          text,
  name          text,
  title         text,
  company       text,
  role          text,
  tags          text[],
  wants_roles   text[],
  what_they_do  text,
  interests_raw text,
  match_everyone boolean,
  source        text,
  similarity    double precision
)
language sql
stable
as $$
  select
    p.id,
    p.phone,
    p.step,
    p.name,
    p.title,
    p.company,
    p.role,
    p.tags,
    p.wants_roles,
    p.what_they_do,
    p.interests_raw,
    p.match_everyone,
    p.source,
    coalesce(1 - (p.embedding <=> me.embedding), 0)::double precision as similarity
  from public.people me
  join public.people p
    on (p.event_key = match_people.event or p.match_everyone)
   and p.step in ('ready', 'waiting')
   and p.id <> me.id
  where me.id = match_people.person_id
  order by p.match_everyone desc, p.embedding <=> me.embedding asc nulls last
  limit greatest(1, least(coalesce(match_limit, 50), 500));
$$;

-- match_notifications ---------------------------------------------------------
-- One row per heads-up text: person_id was told about matched_person_id.
create table if not exists public.match_notifications (
  id                 bigint generated always as identity primary key,
  person_id          uuid not null references public.people (id) on delete cascade,
  matched_person_id  uuid not null references public.people (id) on delete cascade,
  sent_at            timestamptz not null default now(),
  unique (person_id, matched_person_id)
);
create index if not exists match_notifications_recent_idx
  on public.match_notifications (person_id, sent_at desc);

-- Claim the right to send one heads-up. Returns false if this pair was already
-- notified, or if the person already got p_max_per_hour heads-ups in the last
-- hour. The per-person lock makes the check and the insert one atomic step.
create or replace function public.claim_match_notification(
  p_person_id uuid,
  p_matched_person_id uuid,
  p_max_per_hour int default 3
)
returns boolean
language plpgsql
as $$
declare
  inserted int;
begin
  perform pg_advisory_xact_lock(hashtextextended(p_person_id::text, 0));

  if (
    select count(*) from public.match_notifications
    where person_id = p_person_id and sent_at > now() - interval '1 hour'
  ) >= p_max_per_hour then
    return false;
  end if;

  insert into public.match_notifications (person_id, matched_person_id)
  values (p_person_id, p_matched_person_id)
  on conflict (person_id, matched_person_id) do nothing;
  get diagnostics inserted = row_count;
  return inserted = 1;
end;
$$;

-- Lock it down: the app uses the service role key on the server only, and the
-- public anon key must not read phone numbers or call these functions.
alter table public.people   enable row level security;
alter table public.turns    enable row level security;
alter table public.counters enable row level security;
alter table public.match_notifications enable row level security;
revoke execute on function public.increment_visits() from public, anon, authenticated;
grant execute on function public.increment_visits() to service_role;
revoke execute on function public.match_people(uuid, text, int) from public, anon, authenticated;
grant execute on function public.match_people(uuid, text, int) to service_role;
revoke execute on function public.claim_match_notification(uuid, uuid, int) from public, anon, authenticated;
grant execute on function public.claim_match_notification(uuid, uuid, int) to service_role;

-- Event names ignore spaces and punctuation: "Merry Shipmas" == "MerryShipmas".
-- Rewrites keys saved by older versions ("name:merry shipmas" -> "name:merryshipmas").
update public.people
set event_key = 'name:' || regexp_replace(substr(event_key, 6), '[^a-z0-9]', '', 'g')
where event_key like 'name:%' and substr(event_key, 6) ~ '[^a-z0-9]';

-- Unique texters --------------------------------------------------------------
-- How many different phone numbers have texted Kinnect through Linq (demo
-- numbers and browser testers excluded). Shown on the landing page.
create or replace function public.count_texters()
returns bigint
language sql stable
as $$
  select count(distinct phone) from public.turns
  where source = 'sms' and direction = 'in' and phone not like '+1-555-%';
$$;
revoke execute on function public.count_texters() from public, anon, authenticated;
grant execute on function public.count_texters() to service_role;

-- Event aliases -------------------------------------------------------------
-- Different spellings and links of one event. The app also compares typed names
-- with known_events() and asks "Did you mean ...?" when it isn't sure.
-- Keep in sync with EVENT_ALIASES in app/event_match.py.
create table if not exists public.event_aliases (
  alias_key   text primary key,
  event_key   text not null,
  event_label text not null
);
alter table public.event_aliases enable row level security;
revoke all on public.event_aliases from anon, authenticated;
grant all on public.event_aliases to service_role;

insert into public.event_aliases (alias_key, event_key, event_label) values
  ('name:merryshipmas',  'name:merryshipmas', 'Merry Shipmas'),
  ('name:merryshipma',   'name:merryshipmas', 'Merry Shipmas'),
  ('name:merryshipmass', 'name:merryshipmas', 'Merry Shipmas'),
  ('name:meryshipmas',   'name:merryshipmas', 'Merry Shipmas'),
  ('luma:9t2p2jjs',      'name:merryshipmas', 'Merry Shipmas')
on conflict (alias_key) do update set
  event_key = excluded.event_key,
  event_label = excluded.event_label;

-- Move people who signed up under an alias onto the one event.
update public.people p
set event_key = a.event_key, event_label = a.event_label
from public.event_aliases a
where p.event_key = a.alias_key
  and (p.event_key <> a.event_key or p.event_label is distinct from a.event_label);

-- Every event key the app knows: aliases, plus what people signed up with.
create or replace function public.known_events()
returns table (match_key text, event_key text, event_label text)
language sql stable
as $$
  select a.alias_key, a.event_key, a.event_label
  from public.event_aliases a
  union all
  select p.event_key, p.event_key, mode() within group (order by p.event_label)
  from public.people p
  where p.event_key is not null and p.step is not null and not coalesce(p.match_everyone, false)
  group by p.event_key;
$$;
revoke execute on function public.known_events() from public, anon, authenticated;
grant execute on function public.known_events() to service_role;

-- Demo bots ------------------------------------------------------------------
-- Bot1-Bot3 match every profile at every event (match_everyone). They're shown
-- with a "(demo)" tag, rank after real people, aren't counted in "X people match
-- you", and are never texted (+1-555 numbers). The app fills in their embeddings
-- on startup when an LLM key is set. Re-running keeps anything the app filled in.
insert into public.people
  (phone, name, title, company, what_they_do, interests_raw, wants_raw,
   role, tags, wants_roles, profile_text, source, step, match_everyone)
values
  ('+1-555-0200', 'Bot1', 'ML Engineer', 'Ledgerly', 'ML Engineer at Ledgerly',
   'RAG, AI agents, evals, open source, chess', 'founders, designers, engineers',
   'ml engineer', '{rag,ai agents,evals,open source,chess}', '{founder,designer,engineer}',
   'Role: ml engineer. Title: ML Engineer at Ledgerly. Interests: rag, ai agents, evals, open source, chess. Wants to meet: founder, designer, engineer.',
   'sms', 'ready', true),
  ('+1-555-0201', 'Bot2', 'Founder', 'Tabletalk', 'Founder at Tabletalk',
   'voice AI, startups, community, product, coffee', 'engineers, investors, designers',
   'founder', '{voice ai,startups,community,product,coffee}', '{engineer,investor,designer}',
   'Role: founder. Title: Founder at Tabletalk. Interests: voice ai, startups, community, product, coffee. Wants to meet: engineer, investor, designer.',
   'sms', 'ready', true),
  ('+1-555-0202', 'Bot3', 'Product Designer', 'Northlight Studio', 'Product Designer at Northlight Studio',
   'design systems, developer experience, UX research, photography', 'founders, engineers, product managers',
   'designer', '{design systems,developer experience,ux research,photography}', '{founder,engineer,product manager}',
   'Role: designer. Title: Product Designer at Northlight Studio. Interests: design systems, developer experience, ux research, photography. Wants to meet: founder, engineer, product manager.',
   'sms', 'ready', true)
on conflict (phone) do update set
  name = excluded.name,
  title = excluded.title,
  company = excluded.company,
  step = 'ready',
  match_everyone = true,
  role = coalesce(public.people.role, excluded.role),
  tags = case when cardinality(public.people.tags) > 0 then public.people.tags else excluded.tags end,
  wants_roles = case when cardinality(public.people.wants_roles) > 0 then public.people.wants_roles else excluded.wants_roles end,
  profile_text = coalesce(public.people.profile_text, excluded.profile_text);

-- Saved match lines (v8) ------------------------------------------------------
-- The "why" and "Open with" lines the model wrote for one person about another,
-- so a repeat MATCHES doesn't call the model again. sig changes when either
-- profile changes, and the lines are rewritten then. Only a cache: the app
-- works without this table.
create table if not exists public.match_copy (
  person_id          uuid not null references public.people (id) on delete cascade,
  matched_person_id  uuid not null references public.people (id) on delete cascade,
  why                text not null,
  opener             text not null,
  sig                text not null,
  updated_at         timestamptz not null default now(),
  primary key (person_id, matched_person_id)
);
alter table public.match_copy enable row level security;
revoke all on public.match_copy from anon, authenticated;
grant all on public.match_copy to service_role;

-- Dashboard, notes and LinkedIn requests (v8) -----------------------------------
-- linkedin: their profile link, only ever shown to someone whose request they approved.
-- dash_token: the secret in their dashboard link (/me/<token>), sent to them by text.
alter table public.people add column if not exists linkedin   text;
alter table public.people add column if not exists dash_token text;
create unique index if not exists people_dash_token_key on public.people (dash_token);

-- One note per person met: what they typed or said, a two-sentence summary and a
-- ready-to-paste LinkedIn note. Private to person_id.
create table if not exists public.memos (
  id                 bigint generated always as identity primary key,
  person_id          uuid not null references public.people (id) on delete cascade,
  matched_person_id  uuid not null references public.people (id) on delete cascade,
  transcript         text not null default '',
  summary            text not null default '',
  linkedin_note      text not null default '',
  created_at         timestamptz not null default now(),
  unique (person_id, matched_person_id)
);

-- "May I have your LinkedIn?" Shared only when the target says yes.
create table if not exists public.linkedin_requests (
  id            bigint generated always as identity primary key,
  requester_id  uuid not null references public.people (id) on delete cascade,
  target_id     uuid not null references public.people (id) on delete cascade,
  status        text not null default 'pending',   -- pending | approved | declined
  created_at    timestamptz not null default now(),
  answered_at   timestamptz,
  unique (requester_id, target_id)
);
create index if not exists linkedin_requests_target_idx on public.linkedin_requests (target_id, status);

-- Ask once per pair, and at most p_max_per_hour asks per person per hour.
-- Returns 'ok', 'duplicate' or 'limit'. Locked per requester, like heads-ups.
create or replace function public.request_linkedin(
  p_requester_id uuid,
  p_target_id uuid,
  p_max_per_hour int default 5
)
returns text
language plpgsql
as $$
declare
  inserted int;
begin
  perform pg_advisory_xact_lock(hashtextextended('li:' || p_requester_id::text, 0));
  if exists (
    select 1 from public.linkedin_requests where requester_id = p_requester_id and target_id = p_target_id
  ) then
    return 'duplicate';
  end if;
  if (
    select count(*) from public.linkedin_requests
    where requester_id = p_requester_id and created_at > now() - interval '1 hour'
  ) >= p_max_per_hour then
    return 'limit';
  end if;
  insert into public.linkedin_requests (requester_id, target_id) values (p_requester_id, p_target_id)
  on conflict (requester_id, target_id) do nothing;
  get diagnostics inserted = row_count;
  return case when inserted = 1 then 'ok' else 'duplicate' end;
end;
$$;

alter table public.memos enable row level security;
alter table public.linkedin_requests enable row level security;
revoke all on public.memos from anon, authenticated;
revoke all on public.linkedin_requests from anon, authenticated;
grant all on public.memos to service_role;
grant all on public.linkedin_requests to service_role;
revoke execute on function public.request_linkedin(uuid, uuid, int) from public, anon, authenticated;
grant execute on function public.request_linkedin(uuid, uuid, int) to service_role;
