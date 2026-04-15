create extension if not exists pgcrypto;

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

create index if not exists bounty_drafts_creator_idx on public.bounty_drafts (creator);

drop trigger if exists set_bounty_drafts_updated_at on public.bounty_drafts;
create trigger set_bounty_drafts_updated_at
before update on public.bounty_drafts
for each row
execute function public.set_updated_at();

alter table public.bounty_drafts enable row level security;
