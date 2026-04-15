'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import toast from 'react-hot-toast';

import { useWallet } from '@/hooks/useWallet';
import { bootstrapDemoDao, getDaoBounties, getDaoLeaderboard, promoteCurrentWalletForDemo } from '@/services/dao.service';
import { DaoBountyFeed, DaoLeaderboard } from '@/types/dao';
import { formatAddress, formatBountyStatus, formatDate } from '@/lib/utils';

const levelTone = {
  newbie: 'bg-[#f5d0a9] text-black',
  intermediate: 'bg-secondary text-black',
  expert: 'bg-primary-container text-black',
} as const;

const levelLabel = {
  newbie: 'Newbie',
  intermediate: 'Intermediate',
  expert: 'Expert',
} as const;

export function DaoLeaderboardClient() {
  const { authToken } = useWallet();
  const [leaderboard, setLeaderboard] = useState<DaoLeaderboard | null>(null);
  const [bountyFeed, setBountyFeed] = useState<DaoBountyFeed | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isBootstrapping, setIsBootstrapping] = useState(false);
  const [isPromotingWallet, setIsPromotingWallet] = useState(false);
  const [selectedStatus, setSelectedStatus] = useState<'all' | 'disputed' | 'under_review' | 'open'>('disputed');

  useEffect(() => {
    let cancelled = false;
    setIsLoading(true);
    setError(null);

    void Promise.all([
      getDaoLeaderboard(authToken || undefined, 25),
      getDaoBounties(authToken || undefined, selectedStatus, 50),
    ])
      .then(([leaderboardData, feedData]) => {
        if (!cancelled) {
          setLeaderboard(leaderboardData);
          setBountyFeed(feedData);
        }
      })
      .catch((fetchError) => {
        if (!cancelled) {
          setError(fetchError instanceof Error ? fetchError.message : 'Unable to load DAO workspace.');
        }
      })
      .finally(() => {
        if (!cancelled) {
          setIsLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [authToken, selectedStatus]);

  if (isLoading) {
    return (
      <div className="rounded-[2rem] border-[4px] border-black bg-surface-container p-6 font-bold text-on-surface shadow-[8px_8px_0px_0px_rgba(0,0,0,1)]">
        Loading DAO leaderboard...
      </div>
    );
  }

  if (error) {
    return (
      <div className="rounded-[2rem] border-[4px] border-black bg-error-container p-6 font-bold text-black shadow-[8px_8px_0px_0px_rgba(0,0,0,1)]">
        {error}
      </div>
    );
  }

  const stats = leaderboard?.stats;
  const leaders = leaderboard?.leaders || [];
  const currentUserProfile = leaderboard?.currentUserProfile || null;
  const reviewTimeoutLabel = leaderboard?.reviewTimeoutLabel || 'review window';
  const bootstrapAddresses = leaderboard?.bootstrapAddresses || [];

  const handleBootstrapDemo = async () => {
    if (!authToken) {
      toast.error('Connect and authenticate a wallet before bootstrapping the DAO demo.');
      return;
    }

    setIsBootstrapping(true);
    const toastId = toast.loading('Seeding real DAO profiles in Supabase...');

    try {
      const nextLeaderboard = await bootstrapDemoDao(authToken);
      setLeaderboard(nextLeaderboard);
      const nextFeed = await getDaoBounties(authToken, selectedStatus, 50);
      setBountyFeed(nextFeed);
      setError(null);
      toast.success('DAO demo data seeded and bounty states synced.', { id: toastId });
    } catch (bootstrapError) {
      toast.error(
        bootstrapError instanceof Error ? bootstrapError.message : 'Unable to bootstrap the DAO demo.',
        { id: toastId }
      );
    } finally {
      setIsBootstrapping(false);
    }
  };

  const handlePromoteCurrentWallet = async () => {
    if (!authToken) {
      toast.error('Connect and authenticate the wallet you want to use for DAO voting.');
      return;
    }

    setIsPromotingWallet(true);
    const toastId = toast.loading('Preparing this wallet for DAO demo voting...');

    try {
      const nextLeaderboard = await promoteCurrentWalletForDemo(authToken, 'expert');
      setLeaderboard(nextLeaderboard);
      const nextFeed = await getDaoBounties(authToken, selectedStatus, 50);
      setBountyFeed(nextFeed);
      setError(null);
      toast.success('This wallet is now demo-ready as an Expert DAO voter.', { id: toastId });
    } catch (promoteError) {
      toast.error(
        promoteError instanceof Error ? promoteError.message : 'Unable to prepare this wallet for DAO voting.',
        { id: toastId }
      );
    } finally {
      setIsPromotingWallet(false);
    }
  };

  return (
    <div className="space-y-8">
      {stats ? (
        <section className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
          <div className="rounded-[1.5rem] border-[4px] border-black bg-secondary p-5 text-black shadow-[6px_6px_0px_0px_rgba(0,0,0,1)]">
            <p className="text-[10px] font-black uppercase tracking-[0.25em] opacity-70">Profiles</p>
            <p className="mt-3 font-headline text-4xl">{stats.totalProfiles}</p>
          </div>
          <div className="rounded-[1.5rem] border-[4px] border-black bg-[#f5d0a9] p-5 text-black shadow-[6px_6px_0px_0px_rgba(0,0,0,1)]">
            <p className="text-[10px] font-black uppercase tracking-[0.25em] opacity-70">Newbies</p>
            <p className="mt-3 font-headline text-4xl">{stats.newbieCount}</p>
          </div>
          <div className="rounded-[1.5rem] border-[4px] border-black bg-[#d7f47a] p-5 text-black shadow-[6px_6px_0px_0px_rgba(0,0,0,1)]">
            <p className="text-[10px] font-black uppercase tracking-[0.25em] opacity-70">Intermediate</p>
            <p className="mt-3 font-headline text-4xl">{stats.intermediateCount}</p>
          </div>
          <div className="rounded-[1.5rem] border-[4px] border-black bg-primary-container p-5 text-black shadow-[6px_6px_0px_0px_rgba(0,0,0,1)]">
            <p className="text-[10px] font-black uppercase tracking-[0.25em] opacity-70">Experts</p>
            <p className="mt-3 font-headline text-4xl">{stats.expertCount}</p>
          </div>
          <div className="rounded-[1.5rem] border-[4px] border-black bg-surface-container p-5 text-on-surface shadow-[6px_6px_0px_0px_rgba(0,0,0,1)]">
            <p className="text-[10px] font-black uppercase tracking-[0.25em] opacity-70">Can Vote</p>
            <p className="mt-3 font-headline text-4xl">{stats.eligibleVoters}</p>
          </div>
        </section>
      ) : null}

      <section className="flex flex-col gap-4 rounded-[2rem] border-[4px] border-black bg-[#f3f1dc] p-6 text-black shadow-[8px_8px_0px_0px_rgba(0,0,0,1)] lg:flex-row lg:items-center lg:justify-between">
        <div>
          <p className="text-xs font-black uppercase tracking-[0.25em] opacity-70">Judge Demo Mode</p>
          <h2 className="mt-2 font-headline text-3xl uppercase">Bootstrap DAO And Sync Live State</h2>
          <p className="mt-3 max-w-3xl text-sm font-semibold leading-7">
            This seeds real Supabase DAO profiles for the bootstrap voters and syncs recent bounty states,
            so expired review windows can auto-escalate while you are presenting. Current review window:
            {' '}{reviewTimeoutLabel}.
          </p>
          {bootstrapAddresses.length ? (
            <p className="mt-3 text-xs font-black uppercase tracking-[0.16em] opacity-60">
              Bootstrap wallets: {bootstrapAddresses.map((address) => formatAddress(address, 6, 4)).join(' • ')}
            </p>
          ) : null}
        </div>
        <button
          type="button"
          onClick={handleBootstrapDemo}
          disabled={isBootstrapping}
          className="rounded-full border-[4px] border-black bg-black px-6 py-4 text-sm font-black uppercase tracking-[0.18em] text-white shadow-[6px_6px_0px_0px_rgba(0,0,0,1)] transition-all hover:translate-x-[2px] hover:translate-y-[2px] hover:shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] disabled:cursor-not-allowed disabled:opacity-70"
        >
          {isBootstrapping ? 'Seeding Demo...' : 'Seed Demo DAO'}
        </button>
      </section>

      <section className="flex flex-col gap-4 rounded-[2rem] border-[4px] border-black bg-white p-6 text-black shadow-[8px_8px_0px_0px_rgba(0,0,0,1)] lg:flex-row lg:items-center lg:justify-between">
        <div>
          <p className="text-xs font-black uppercase tracking-[0.25em] opacity-70">Easy Voting Flow</p>
          <h2 className="mt-2 font-headline text-3xl uppercase">Use Any Wallet As A Demo Voter</h2>
          <p className="mt-3 max-w-3xl text-sm font-semibold leading-7">
            Instead of remembering special DAO credentials, connect any separate wallet here and promote it to an Expert demo voter.
            Then use the bounty list below to open any disputed or under-review bounty from any creator wallet.
          </p>
        </div>
        <button
          type="button"
          onClick={handlePromoteCurrentWallet}
          disabled={isPromotingWallet}
          className="rounded-full border-[4px] border-black bg-primary-container px-6 py-4 text-sm font-black uppercase tracking-[0.18em] text-black shadow-[6px_6px_0px_0px_rgba(0,0,0,1)] transition-all hover:translate-x-[2px] hover:translate-y-[2px] hover:shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] disabled:cursor-not-allowed disabled:opacity-70"
        >
          {isPromotingWallet ? 'Preparing Wallet...' : 'Make This Wallet Expert'}
        </button>
      </section>

      <section className="grid gap-6 xl:grid-cols-[1.6fr_1fr]">
        <div className="rounded-[2rem] border-[4px] border-black bg-surface-container p-6 shadow-[8px_8px_0px_0px_rgba(0,0,0,1)] md:p-8">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <p className="text-xs font-black uppercase tracking-[0.25em] text-on-surface-variant">
                Reputation And Voting
              </p>
              <h2 className="mt-3 font-headline text-3xl uppercase text-on-surface md:text-4xl">
                DAO Leaderboard
              </h2>
            </div>
            <div className="rounded-full border-[3px] border-black bg-black px-4 py-2 text-[11px] font-black uppercase tracking-[0.2em] text-white">
              Seed Jurors: {stats?.seedJurors ?? 0}
            </div>
          </div>

          <div className="mt-6 space-y-4">
            {leaders.length ? (
              leaders.map((leader) => (
                <article
                  key={leader.address}
                  className="grid gap-4 rounded-[1.5rem] border-[4px] border-black bg-white p-4 text-black shadow-[5px_5px_0px_0px_rgba(0,0,0,1)] md:grid-cols-[72px_1fr_auto]"
                >
                  <div className="flex h-14 w-14 items-center justify-center rounded-2xl border-[3px] border-black bg-secondary font-headline text-2xl">
                    {leader.rank}
                  </div>
                  <div>
                    <div className="flex flex-wrap items-center gap-3">
                      <p className="font-black uppercase tracking-wide">
                        {formatAddress(leader.address, 14, 8)}
                      </p>
                      <span className={`rounded-full border-[3px] border-black px-3 py-1 text-[11px] font-black uppercase ${levelTone[leader.reputationLevel]}`}>
                        {levelLabel[leader.reputationLevel]}
                      </span>
                      {leader.isSeedJuror ? (
                        <span className="rounded-full border-[3px] border-black bg-black px-3 py-1 text-[11px] font-black uppercase text-white">
                          Bootstrap Voter
                        </span>
                      ) : null}
                    </div>
                    <div className="mt-3 grid gap-2 text-sm font-bold text-black/80 sm:grid-cols-2">
                      <p>Reputation: {leader.reputation}</p>
                      <p>Vote Power: {leader.votePower}</p>
                      <p>Gov Tokens: {leader.governanceTokens}</p>
                      <p>Correct Votes: {leader.majorityVotes}</p>
                      <p>Completed Tasks: {leader.completedTasks}</p>
                      <p>Dispute Wins: {leader.disputeWins}</p>
                    </div>
                  </div>
                  <div className="flex items-start justify-start md:justify-end">
                    <div className="rounded-2xl border-[3px] border-black bg-surface px-4 py-3 text-xs font-black uppercase tracking-[0.18em]">
                      {leader.canVote ? 'Voting Enabled' : 'Read Only'}
                    </div>
                  </div>
                </article>
              ))
            ) : (
              <div className="rounded-[1.5rem] border-[4px] border-dashed border-black bg-white p-6 text-sm font-bold text-black">
                No DAO profiles yet. Connect wallets, create disputes, and approve work to start building the leaderboard.
              </div>
            )}
          </div>
        </div>

        <div className="space-y-6">
          {currentUserProfile ? (
            <section className="rounded-[2rem] border-[4px] border-black bg-secondary p-6 text-black shadow-[8px_8px_0px_0px_rgba(0,0,0,1)]">
              <p className="text-xs font-black uppercase tracking-[0.25em] opacity-70">Your Profile</p>
              <h3 className="mt-3 font-headline text-3xl uppercase">
                {levelLabel[currentUserProfile.reputationLevel]}
              </h3>
              <div className="mt-5 space-y-2 text-sm font-bold">
                <p>Reputation: {currentUserProfile.reputation}</p>
                <p>Vote Power: {currentUserProfile.votePower}</p>
                <p>Gov Tokens: {currentUserProfile.governanceTokens}</p>
                <p>Successful Projects: {currentUserProfile.successfulSubmissions}</p>
                <p>Partial Work Rewards: {currentUserProfile.partialWorkRewards}</p>
              </div>
            </section>
          ) : null}

          <section className="rounded-[2rem] border-[4px] border-black bg-primary-container p-6 text-black shadow-[8px_8px_0px_0px_rgba(0,0,0,1)]">
            <p className="text-xs font-black uppercase tracking-[0.25em] opacity-70">Level Rules</p>
            <div className="mt-4 space-y-3 text-sm font-bold leading-7">
              <p>0-39: Newbie. Cannot vote.</p>
              <p>40-74: Intermediate. Medium DAO voting power.</p>
              <p>75-100: Expert. High DAO voting power.</p>
            </div>
          </section>

          <section className="rounded-[2rem] border-[4px] border-black bg-[#f3f1dc] p-6 text-black shadow-[8px_8px_0px_0px_rgba(0,0,0,1)]">
            <p className="text-xs font-black uppercase tracking-[0.25em] opacity-70">Reputation Flow</p>
            <div className="mt-4 space-y-3 text-sm font-bold leading-7">
              <p>Successful project: +5 reputation.</p>
              <p>Task complete: +2 reputation.</p>
              <p>Dispute win: +3 reputation.</p>
              <p>Correct vote: +2 reputation.</p>
              <p>Dispute loss: -5 reputation.</p>
              <p>Wrong vote: -3 reputation.</p>
              <p>50%+ AI completion can unlock a small effort reward.</p>
              <p>80%+ AI completion can unlock a higher effort reward.</p>
            </div>
          </section>
        </div>
      </section>

      <section className="rounded-[2rem] border-[4px] border-black bg-surface-container p-6 shadow-[8px_8px_0px_0px_rgba(0,0,0,1)] md:p-8">
        <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
          <div>
            <p className="text-xs font-black uppercase tracking-[0.25em] text-on-surface-variant">
              DAO Voting Workspace
            </p>
            <h2 className="mt-3 font-headline text-3xl uppercase text-on-surface md:text-4xl">
              All Bounties Across Wallets
            </h2>
            <p className="mt-3 max-w-3xl text-sm font-semibold leading-7 text-on-surface-variant">
              Filter to disputed bounties for live DAO votes, or scan all recent bounties created by any wallet on the platform.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {(['disputed', 'under_review', 'open', 'all'] as const).map((status) => (
              <button
                key={status}
                type="button"
                onClick={() => setSelectedStatus(status)}
                className={`rounded-full border-[3px] border-black px-4 py-2 text-xs font-black uppercase tracking-[0.15em] ${
                  selectedStatus === status ? 'bg-black text-white' : 'bg-white text-black'
                }`}
              >
                {status.replace('_', ' ')}
              </button>
            ))}
          </div>
        </div>

        <div className="mt-6 space-y-4">
          {bountyFeed?.items?.length ? (
            bountyFeed.items.map((bounty) => (
              <article
                key={bounty.id}
                className="grid gap-4 rounded-[1.5rem] border-[4px] border-black bg-white p-5 text-black shadow-[5px_5px_0px_0px_rgba(0,0,0,1)] md:grid-cols-[1.6fr_auto]"
              >
                <div>
                  <div className="flex flex-wrap items-center gap-3">
                    <h3 className="font-headline text-2xl uppercase">{bounty.title}</h3>
                    <span className="rounded-full border-[3px] border-black bg-secondary-container px-3 py-1 text-[11px] font-black uppercase">
                      {formatBountyStatus(bounty.status)}
                    </span>
                  </div>
                  <p className="mt-3 max-w-3xl text-sm font-semibold leading-7 text-black/75">
                    {bounty.description}
                  </p>
                  <div className="mt-4 grid gap-2 text-sm font-bold text-black/80 sm:grid-cols-2 xl:grid-cols-4">
                    <p>Reward: {bounty.reward} ALGO</p>
                    <p>Creator: {formatAddress(bounty.creator, 8, 5)}</p>
                    <p>Deadline: {formatDate(bounty.deadline)}</p>
                    <p>Escrow: {bounty.escrowMode || 'account'}</p>
                  </div>
                  {bounty.autoDisputedAt ? (
                    <p className="mt-3 text-xs font-black uppercase tracking-[0.15em] text-error">
                      Auto disputed at {formatDate(bounty.autoDisputedAt)}
                    </p>
                  ) : null}
                </div>
                <div className="flex items-start justify-start md:justify-end">
                  <Link
                    href={`/bounties/${bounty.id}`}
                    className="rounded-full border-[4px] border-black bg-primary-container px-5 py-3 text-xs font-black uppercase tracking-[0.18em] text-black shadow-[5px_5px_0px_0px_rgba(0,0,0,1)] transition-all hover:translate-x-[2px] hover:translate-y-[2px] hover:shadow-[3px_3px_0px_0px_rgba(0,0,0,1)]"
                  >
                    {bounty.status === 'disputed' ? 'Open DAO Vote' : 'Open Bounty'}
                  </Link>
                </div>
              </article>
            ))
          ) : (
            <div className="rounded-[1.5rem] border-[4px] border-dashed border-black bg-white p-6 text-sm font-bold text-black">
              No bounties found for the selected filter yet.
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
