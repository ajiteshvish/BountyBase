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

create table if not exists public.bounties (
  id uuid primary key default gen_random_uuid(),
  title text not null check (char_length(trim(title)) between 3 and 140),
  description text not null check (char_length(trim(description)) between 10 and 5000),
  reward numeric(20, 6) not null check (reward > 0),
  deadline timestamptz not null,
  creator text not null,
  "escrowAddress" text not null unique,
  "escrowSecret" text not null,
  status text not null check (status in ('pending_funding', 'open', 'under_review', 'disputed', 'expired', 'completed', 'refunded')),
  "fundingTxId" text unique,
  winner text,
  "winnerSubmissionId" uuid,
  "payoutTxId" text unique,
  deliverables text,
  "acceptanceCriteria" text,
  "requiredSkills" text[] not null default '{}',
  complexity text check (complexity in ('low', 'medium', 'high')),
  "estimatedDurationDays" integer check ("estimatedDurationDays" > 0),
  "aiGeneratedFromBrief" boolean not null default false,
  "createdAt" timestamptz not null default timezone('utc', now()),
  "updatedAt" timestamptz not null default timezone('utc', now())
);

alter table public.bounties
  add column if not exists "reviewStartedAt" timestamptz null,
  add column if not exists "autoDisputedAt" timestamptz null;

create table if not exists public.submissions (
  id uuid primary key default gen_random_uuid(),
  "bountyId" uuid not null references public.bounties(id) on delete cascade,
  submitter text not null,
  description text not null check (char_length(trim(description)) between 10 and 5000),
  "proofLink" text not null check (char_length(trim("proofLink")) between 8 and 2048),
  status text not null default 'pending' check (status in ('pending', 'approved', 'rejected')),
  "submittedAt" timestamptz not null default timezone('utc', now()),
  "updatedAt" timestamptz not null default timezone('utc', now()),
  unique ("bountyId", submitter)
);

create table if not exists public.submission_drafts (
  id uuid primary key default gen_random_uuid(),
  "bountyId" uuid not null references public.bounties(id) on delete cascade,
  submitter text not null,
  description text not null check (char_length(trim(description)) between 10 and 5000),
  "proofLink" text not null check (char_length(trim("proofLink")) between 8 and 2048),
  status text not null default 'draft' check (status in ('draft')),
  "aiReview" jsonb,
  "createdAt" timestamptz not null default timezone('utc', now()),
  "updatedAt" timestamptz not null default timezone('utc', now()),
  unique ("bountyId", submitter)
);

create table if not exists public.bounty_drafts (
  id uuid primary key default gen_random_uuid(),
  creator text not null unique,
  title text not null default '' check (char_length(title) <= 140),
  description text not null default '' check (char_length(description) <= 5000),
  deliverables text,
  "acceptanceCriteria" text,
  "requiredSkills" text[] not null default '{}',
  complexity text check (complexity in ('low', 'medium', 'high')),
  "estimatedDurationDays" integer check ("estimatedDurationDays" > 0),
  reward numeric(20, 6),
  deadline text,
  "blueprintSummary" text,
  "blueprintProvider" text,
  "hasGeneratedPlan" boolean not null default false,
  "aiGeneratedFromBrief" boolean not null default false,
  "createdAt" timestamptz not null default timezone('utc', now()),
  "updatedAt" timestamptz not null default timezone('utc', now())
);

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

alter table public.bounties
  drop constraint if exists bounties_winner_submission_fk;

alter table public.bounties
  add constraint bounties_winner_submission_fk
  foreign key ("winnerSubmissionId")
  references public.submissions(id)
  on delete set null;

create table if not exists public.auth_challenges (
  address text primary key,
  "nonceHash" text not null,
  "expiresAt" bigint not null check ("expiresAt" > 0),
  "createdAt" timestamptz not null default timezone('utc', now())
);

create table if not exists public.dispute_cases (
  id uuid primary key default gen_random_uuid(),
  "bountyId" uuid not null unique references public.bounties(id) on delete cascade,
  status text not null default 'open' check (status in ('open', 'resolved', 'manual_execution_required')),
  quorum integer not null check (quorum > 0),
  "eligibleJurors" text[] not null default '{}',
  "createdBy" text not null,
  resolution text null check (resolution in ('approve_submission', 'refund_creator')),
  "resolutionSubmissionId" uuid null references public.submissions(id) on delete set null,
  "resolutionWinner" text null,
  "resolutionTxId" text null,
  "createdAt" timestamptz not null default timezone('utc', now()),
  "resolvedAt" timestamptz null
);

alter table public.dispute_cases
  add column if not exists "autoTriggered" boolean not null default false,
  add column if not exists "autoTriggeredAt" timestamptz null,
  add column if not exists "resolutionWeight" integer null;

create table if not exists public.dispute_votes (
  id uuid primary key default gen_random_uuid(),
  "caseId" uuid not null references public.dispute_cases(id) on delete cascade,
  "bountyId" uuid not null references public.bounties(id) on delete cascade,
  juror text not null,
  decision text not null check (decision in ('approve_submission', 'refund_creator')),
  "submissionId" uuid null references public.submissions(id) on delete set null,
  "createdAt" timestamptz not null default timezone('utc', now())
);

alter table public.dispute_votes
  add column if not exists "voteWeight" integer not null default 1,
  add column if not exists "reputationSnapshot" integer not null default 0,
  add column if not exists "tokenSnapshot" integer not null default 0;

create index if not exists idx_bounties_creator on public.bounties (creator);
create index if not exists idx_bounties_status_created_at on public.bounties (status, "createdAt" desc);
create index if not exists idx_bounties_deadline on public.bounties (deadline);
create index if not exists idx_submissions_bounty_status on public.submissions ("bountyId", status);
create index if not exists idx_submissions_submitter on public.submissions (submitter);
create index if not exists idx_submission_drafts_bounty_submitter on public.submission_drafts ("bountyId", submitter);
create index if not exists bounty_drafts_creator_idx on public.bounty_drafts (creator);
create index if not exists idx_auth_challenges_expires_at on public.auth_challenges ("expiresAt");
create index if not exists dispute_cases_status_idx on public.dispute_cases (status);
create unique index if not exists dispute_votes_case_juror_uidx on public.dispute_votes ("caseId", juror);
create index if not exists dispute_votes_bounty_idx on public.dispute_votes ("bountyId");
create index if not exists dispute_votes_case_weight_idx on public.dispute_votes ("caseId", "voteWeight" desc);
create index if not exists dao_profiles_reputation_idx on public.dao_profiles (reputation desc);
create index if not exists dao_reward_events_address_idx on public.dao_reward_events (address, "createdAt" desc);
create index if not exists dao_reward_events_case_idx on public.dao_reward_events ("caseId");

drop trigger if exists set_bounties_updated_at on public.bounties;
create trigger set_bounties_updated_at
before update on public.bounties
for each row
execute function public.set_updated_at();

drop trigger if exists set_submissions_updated_at on public.submissions;
create trigger set_submissions_updated_at
before update on public.submissions
for each row
execute function public.set_updated_at();

drop trigger if exists set_submission_drafts_updated_at on public.submission_drafts;
create trigger set_submission_drafts_updated_at
before update on public.submission_drafts
for each row
execute function public.set_updated_at();

drop trigger if exists set_bounty_drafts_updated_at on public.bounty_drafts;
create trigger set_bounty_drafts_updated_at
before update on public.bounty_drafts
for each row
execute function public.set_updated_at();

drop trigger if exists set_dao_profiles_updated_at on public.dao_profiles;
create trigger set_dao_profiles_updated_at
before update on public.dao_profiles
for each row
execute function public.set_updated_at();

alter table public.bounties enable row level security;
alter table public.submissions enable row level security;
alter table public.submission_drafts enable row level security;
alter table public.bounty_drafts enable row level security;
alter table public.auth_challenges enable row level security;
alter table public.dispute_cases enable row level security;
alter table public.dispute_votes enable row level security;
alter table public.dao_profiles enable row level security;
alter table public.dao_reward_events enable row level security;
