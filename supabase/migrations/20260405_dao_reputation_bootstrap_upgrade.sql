create extension if not exists pgcrypto;

create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
  new."updatedAt" = timezone('utc', now());
  return new;
end;
$$;

create table if not exists public.dao_profiles (
  address text primary key,
  reputation integer not null default 0 check (reputation >= 0),
  "governanceTokens" integer not null default 0 check ("governanceTokens" >= 0),
  "isSeedJuror" boolean not null default false,
  "successfulSubmissions" integer not null default 0 check ("successfulSubmissions" >= 0),
  "completedTasks" integer not null default 0 check ("completedTasks" >= 0),
  "disputeWins" integer not null default 0 check ("disputeWins" >= 0),
  "disputeLosses" integer not null default 0 check ("disputeLosses" >= 0),
  "creatorRefunds" integer not null default 0 check ("creatorRefunds" >= 0),
  "totalVotes" integer not null default 0 check ("totalVotes" >= 0),
  "majorityVotes" integer not null default 0 check ("majorityVotes" >= 0),
  "minorityVotes" integer not null default 0 check ("minorityVotes" >= 0),
  "partialWorkRewards" integer not null default 0 check ("partialWorkRewards" >= 0),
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
    'correct_vote_reward',
    'wrong_vote_penalty',
    'creator_inactivity_penalty',
    'approved_submission_reward',
    'successful_project_reward',
    'task_completed_reward',
    'dispute_win_reward',
    'dispute_loss_penalty',
    'partial_work_reward'
  )),
  "tokenDelta" integer not null default 0,
  "reputationDelta" integer not null default 0,
  metadata jsonb not null default '{}'::jsonb,
  "createdAt" timestamptz not null default timezone('utc', now())
);

alter table public.dao_profiles
  alter column reputation set default 0,
  alter column "governanceTokens" set default 0,
  add column if not exists "completedTasks" integer not null default 0 check ("completedTasks" >= 0),
  add column if not exists "disputeWins" integer not null default 0 check ("disputeWins" >= 0),
  add column if not exists "disputeLosses" integer not null default 0 check ("disputeLosses" >= 0),
  add column if not exists "partialWorkRewards" integer not null default 0 check ("partialWorkRewards" >= 0);

alter table public.dao_reward_events
  drop constraint if exists "dao_reward_events_eventType_check";

alter table public.dao_reward_events
  add constraint "dao_reward_events_eventType_check"
  check ("eventType" in (
    'majority_reward',
    'minority_penalty',
    'correct_vote_reward',
    'wrong_vote_penalty',
    'creator_inactivity_penalty',
    'approved_submission_reward',
    'successful_project_reward',
    'task_completed_reward',
    'dispute_win_reward',
    'dispute_loss_penalty',
    'partial_work_reward'
  ));

create index if not exists dao_profiles_reputation_idx on public.dao_profiles (reputation desc);
create index if not exists dao_reward_events_address_idx on public.dao_reward_events (address, "createdAt" desc);
create index if not exists dao_reward_events_case_idx on public.dao_reward_events ("caseId");

drop trigger if exists set_dao_profiles_updated_at on public.dao_profiles;
create trigger set_dao_profiles_updated_at
before update on public.dao_profiles
for each row
execute function public.set_updated_at();

alter table public.dao_profiles enable row level security;
alter table public.dao_reward_events enable row level security;

update public.dao_profiles
set
  reputation = 0,
  "governanceTokens" = 0
where
  coalesce("isSeedJuror", false) = false
  and coalesce("successfulSubmissions", 0) = 0
  and coalesce("creatorRefunds", 0) = 0
  and coalesce("totalVotes", 0) = 0
  and coalesce("majorityVotes", 0) = 0
  and coalesce("minorityVotes", 0) = 0
  and coalesce("inactivityStrikes", 0) = 0
  and coalesce("completedTasks", 0) = 0
  and coalesce("disputeWins", 0) = 0
  and coalesce("disputeLosses", 0) = 0
  and coalesce("partialWorkRewards", 0) = 0;
