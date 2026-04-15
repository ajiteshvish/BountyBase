create extension if not exists pgcrypto;

alter table public.bounties
  add column if not exists "reviewStartedAt" timestamptz null,
  add column if not exists "autoDisputedAt" timestamptz null;

create table if not exists public.dao_profiles (
  address text primary key,
  reputation integer not null default 100 check (reputation >= 0),
  "governanceTokens" integer not null default 25 check ("governanceTokens" >= 0),
  "isSeedJuror" boolean not null default false,
  "successfulSubmissions" integer not null default 0 check ("successfulSubmissions" >= 0),
  "creatorRefunds" integer not null default 0 check ("creatorRefunds" >= 0),
  "totalVotes" integer not null default 0 check ("totalVotes" >= 0),
  "majorityVotes" integer not null default 0 check ("majorityVotes" >= 0),
  "minorityVotes" integer not null default 0 check ("minorityVotes" >= 0),
  "inactivityStrikes" integer not null default 0 check ("inactivityStrikes" >= 0),
  "createdAt" timestamptz not null default timezone('utc', now()),
  "updatedAt" timestamptz not null default timezone('utc', now())
);

create table if not exists public.dao_reward_events (
  id uuid primary key default gen_random_uuid(),
  address text not null references public.dao_profiles(address) on delete cascade,
  "bountyId" uuid null references public.bounties(id) on delete cascade,
  "caseId" uuid null references public.dispute_cases(id) on delete cascade,
  "submissionId" uuid null references public.submissions(id) on delete set null,
  "eventType" text not null check ("eventType" in (
    'majority_reward',
    'minority_penalty',
    'creator_inactivity_penalty',
    'approved_submission_reward'
  )),
  "tokenDelta" integer not null default 0,
  "reputationDelta" integer not null default 0,
  metadata jsonb not null default '{}'::jsonb,
  "createdAt" timestamptz not null default timezone('utc', now())
);

alter table public.dispute_cases
  add column if not exists "autoTriggered" boolean not null default false,
  add column if not exists "autoTriggeredAt" timestamptz null,
  add column if not exists "resolutionWeight" integer null;

alter table public.dispute_votes
  add column if not exists "voteWeight" integer not null default 1,
  add column if not exists "reputationSnapshot" integer not null default 0,
  add column if not exists "tokenSnapshot" integer not null default 0;

create index if not exists dao_profiles_reputation_idx on public.dao_profiles (reputation desc);
create index if not exists dao_reward_events_address_idx on public.dao_reward_events (address, "createdAt" desc);
create index if not exists dao_reward_events_case_idx on public.dao_reward_events ("caseId");
create index if not exists dispute_votes_case_weight_idx on public.dispute_votes ("caseId", "voteWeight" desc);

drop trigger if exists set_dao_profiles_updated_at on public.dao_profiles;
create trigger set_dao_profiles_updated_at
before update on public.dao_profiles
for each row
execute function public.set_updated_at();

alter table public.dao_profiles enable row level security;
alter table public.dao_reward_events enable row level security;
