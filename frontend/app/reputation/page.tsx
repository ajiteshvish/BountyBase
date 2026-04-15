import { DaoLeaderboardClient } from '@/components/dao/DaoLeaderboardClient';

export default function ReputationPage() {
  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-8">
      <header className="rounded-[2rem] border-[4px] border-black bg-secondary p-6 text-black shadow-[8px_8px_0px_0px_rgba(0,0,0,1)] md:p-10">
        <p className="text-xs font-black uppercase tracking-[0.3em]">DAO Governance</p>
        <h1 className="mt-4 font-headline text-4xl uppercase leading-none md:text-6xl">
          Reputation
          <br />
          Leaderboard
        </h1>
        <p className="mt-5 max-w-4xl text-base font-semibold leading-7 md:text-lg">
          Track who has earned trust on the platform, who can vote in disputes, and how
          reputation grows from successful delivery, correct voting, and consistent work quality.
        </p>
      </header>

      <DaoLeaderboardClient />
    </div>
  );
}
