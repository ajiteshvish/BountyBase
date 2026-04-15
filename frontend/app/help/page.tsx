import Link from 'next/link';

const roleGuides = [
  {
    title: 'Guest / New User',
    points: [
      'Connect a wallet first to unlock protected actions.',
      'Browse open bounties, funding state, and dispute outcomes before participating.',
      'If you are new, your DAO reputation starts at newbie level and grows from activity.',
    ],
  },
  {
    title: 'Client',
    points: [
      'Create a bounty with just a title and project description, then review the AI-generated blueprint.',
      'Edit deliverables, acceptance criteria, reward, and timeline before funding escrow.',
      'After submissions arrive, approve a winner within the review window or let the review auto-escalate into DAO dispute.',
    ],
  },
  {
    title: 'Freelancer',
    points: [
      'Save a draft submission first and use AI review to improve quality before final submission.',
      'Only final submission goes to the client and, for contract bounties, only that step touches the chain.',
      'Good delivery, completed work, and dispute wins improve your reputation over time.',
    ],
  },
  {
    title: 'DAO Voter',
    points: [
      'Newbie wallets cannot vote. Intermediate and Expert wallets can vote with weighted power.',
      'Correct voting increases reputation and tokens. Wrong voting reduces both.',
      'Bootstrap voting starts with the first trusted wallets, then gradually transitions to real community governance.',
    ],
  },
];

const workflow = [
  'Connect wallet and authenticate.',
  'Client creates and funds a bounty.',
  'Freelancer saves draft, reads AI review, then finalizes submission.',
  'Client approves payout or waits past the review window.',
  'If disputed, DAO voting decides payout or refund.',
  'Reputation and governance rewards update after the final outcome.',
];

const testingGuide = [
  'Use wallet A as client and wallet B as freelancer.',
  'Create a new bounty, fund it, and confirm it moves to open state.',
  'From wallet B, save a submission draft, then finalize it.',
  'Set a near-future deadline with time included, then watch the bounty auto-shift into review.',
  'From wallet A, either approve the work or wait for auto-dispute / mark the bounty disputed.',
  'Use trusted / bootstrap wallets to vote and then refresh the bounty page to inspect the DAO result.',
  'Open the Reputation page and use Seed Demo DAO to sync bootstrap voters before showing the leaderboard.',
];

export default function HelpPage() {
  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-8">
      <header className="rounded-[2rem] border-[4px] border-black bg-primary-container p-6 text-black shadow-[8px_8px_0px_0px_rgba(0,0,0,1)] md:p-10">
        <p className="text-xs font-black uppercase tracking-[0.3em]">Help Center</p>
        <h1 className="mt-4 font-headline text-4xl uppercase leading-none md:text-6xl">
          How To Use
          <br />
          BountyBase
        </h1>
        <p className="mt-5 max-w-4xl text-base font-semibold leading-7 md:text-lg">
          A role-wise guide for clients, freelancers, and DAO voters so you can quickly understand
          the platform, demo it cleanly, and test the full lifecycle end to end.
        </p>
      </header>

      <section className="grid gap-6 xl:grid-cols-2">
        {roleGuides.map((guide) => (
          <article
            key={guide.title}
            className="rounded-[2rem] border-[4px] border-black bg-surface-container p-6 shadow-[8px_8px_0px_0px_rgba(0,0,0,1)]"
          >
            <h2 className="font-headline text-2xl uppercase text-on-surface">{guide.title}</h2>
            <div className="mt-5 space-y-3">
              {guide.points.map((point) => (
                <p key={point} className="text-sm font-semibold leading-7 text-on-surface-variant md:text-base">
                  {point}
                </p>
              ))}
            </div>
          </article>
        ))}
      </section>

      <section className="grid gap-6 xl:grid-cols-[1.2fr_1fr]">
        <article className="rounded-[2rem] border-[4px] border-black bg-secondary p-6 text-black shadow-[8px_8px_0px_0px_rgba(0,0,0,1)] md:p-8">
          <h2 className="font-headline text-3xl uppercase md:text-4xl">Step By Step Flow</h2>
          <div className="mt-6 space-y-4">
            {workflow.map((step, index) => (
              <div
                key={step}
                className="flex gap-4 rounded-[1.5rem] border-[4px] border-black bg-white p-4 shadow-[5px_5px_0px_0px_rgba(0,0,0,1)]"
              >
                <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl border-[3px] border-black bg-black font-headline text-xl text-white">
                  {index + 1}
                </div>
                <p className="pt-1 text-sm font-bold leading-7 md:text-base">{step}</p>
              </div>
            ))}
          </div>
        </article>

        <article className="rounded-[2rem] border-[4px] border-black bg-[#f3f1dc] p-6 text-black shadow-[8px_8px_0px_0px_rgba(0,0,0,1)] md:p-8">
          <h2 className="font-headline text-3xl uppercase md:text-4xl">Testing Guide</h2>
          <div className="mt-6 space-y-3">
            {testingGuide.map((item) => (
              <p key={item} className="text-sm font-semibold leading-7 md:text-base">
                {item}
              </p>
            ))}
          </div>
          <div className="mt-8 flex flex-wrap gap-4">
            <Link
              href="/create"
              className="rounded-full border-[3px] border-black bg-black px-6 py-3 text-sm font-black uppercase tracking-wide text-white"
            >
              Create Bounty
            </Link>
            <Link
              href="/reputation"
              className="rounded-full border-[3px] border-black bg-white px-6 py-3 text-sm font-black uppercase tracking-wide"
            >
              Open Reputation
            </Link>
            <Link
              href="/docs"
              className="rounded-full border-[3px] border-black bg-secondary px-6 py-3 text-sm font-black uppercase tracking-wide text-black"
            >
              Read Docs
            </Link>
          </div>
        </article>
      </section>
    </div>
  );
}
