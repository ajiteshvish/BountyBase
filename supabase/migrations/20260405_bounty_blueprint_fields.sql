alter table public.bounties
  add column if not exists deliverables text null,
  add column if not exists "acceptanceCriteria" text null,
  add column if not exists "requiredSkills" text[] not null default '{}',
  add column if not exists complexity text null check (complexity in ('low', 'medium', 'high')),
  add column if not exists "estimatedDurationDays" integer null check ("estimatedDurationDays" > 0),
  add column if not exists "aiGeneratedFromBrief" boolean not null default false;
