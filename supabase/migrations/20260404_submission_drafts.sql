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

create index if not exists idx_submission_drafts_bounty_submitter
on public.submission_drafts ("bountyId", submitter);

drop trigger if exists set_submission_drafts_updated_at on public.submission_drafts;
create trigger set_submission_drafts_updated_at
before update on public.submission_drafts
for each row
execute function public.set_updated_at();

alter table public.submission_drafts enable row level security;
