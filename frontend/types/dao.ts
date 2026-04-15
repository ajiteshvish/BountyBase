import { Bounty } from '@/types/bounty';

export type DaoDecision = 'approve_submission' | 'refund_creator';
export type DaoCaseStatus = 'open' | 'resolved' | 'manual_execution_required';

export interface DaoProfile {
  address: string;
  reputation: number;
  reputationLevel: 'newbie' | 'intermediate' | 'expert';
  governanceTokens: number;
  isSeedJuror: boolean;
  successfulSubmissions: number;
  completedTasks: number;
  disputeWins: number;
  disputeLosses: number;
  creatorRefunds: number;
  totalVotes: number;
  majorityVotes: number;
  minorityVotes: number;
  partialWorkRewards: number;
  inactivityStrikes: number;
  votePower: number;
  canVote: boolean;
}

export interface DaoVote {
  id: string;
  juror: string;
  decision: DaoDecision;
  submissionId?: string | null;
  voteWeight?: number;
  reputationSnapshot?: number;
  tokenSnapshot?: number;
  createdAt?: string | null;
}

export interface DaoTally {
  decision: DaoDecision;
  submissionId?: string | null;
  winnerAddress?: string | null;
  voteCount: number;
  totalWeight: number;
}

export interface DaoRewardPolicy {
  correctVoteRewardTokens: number;
  correctVoteRewardReputation: number;
  wrongVotePenaltyTokens: number;
  wrongVotePenaltyReputation: number;
  partialWorkMediumThreshold: number;
  partialWorkHighThreshold: number;
  partialWorkMediumTokens: number;
  partialWorkMediumReputation: number;
  partialWorkHighTokens: number;
  partialWorkHighReputation: number;
}

export interface DaoLeaderboardEntry extends DaoProfile {
  rank: number;
}

export interface DaoLeaderboardStats {
  totalProfiles: number;
  newbieCount: number;
  intermediateCount: number;
  expertCount: number;
  eligibleVoters: number;
  seedJurors: number;
}

export interface DaoLeaderboard {
  leaders: DaoLeaderboardEntry[];
  currentUserProfile?: DaoProfile | null;
  seededProfiles?: DaoProfile[];
  bootstrapAddresses?: string[];
  reviewTimeoutSeconds?: number;
  reviewTimeoutLabel?: string;
  stats: DaoLeaderboardStats;
}

export interface DaoBountyFeed {
  items: Bounty[];
  status: string;
  currentUserProfile?: DaoProfile | null;
}

export interface DisputeCase {
  id: string;
  bountyId: string;
  status: DaoCaseStatus;
  quorum: number;
  eligibleJurors: string[];
  isJuror: boolean;
  canVote: boolean;
  minimumReputationToVote: number;
  currentUserProfile?: DaoProfile | null;
  currentUserVote?: DaoVote | null;
  voteCount: number;
  totalVoteWeight: number;
  votes: DaoVote[];
  tallies: DaoTally[];
  resolution?: DaoDecision | null;
  resolutionSubmissionId?: string | null;
  resolutionWinner?: string | null;
  resolutionTxId?: string | null;
  resolutionWeight?: number | null;
  resolvedAt?: string | null;
  autoTriggered?: boolean;
  autoTriggeredAt?: string | null;
  reviewTimeoutSeconds?: number;
  reviewTimeoutLabel?: string | null;
  nextAutoDisputeAt?: string | null;
  escrowMode: 'account' | 'contract';
  rewardPolicy: DaoRewardPolicy;
}
