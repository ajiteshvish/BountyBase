import { getApiUrl, readApiError } from '@/lib/api';
import { DaoBountyFeed, DaoLeaderboard, DisputeCase } from '@/types/dao';

export async function getDisputeCaseStatus(
  bountyId: string,
  authToken?: string
): Promise<DisputeCase | null> {
  const headers: Record<string, string> = {};
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`;
  }

  const res = await fetch(getApiUrl(`/api/dao/status?bountyId=${bountyId}`), {
    cache: 'no-store',
    headers,
  });

  if (res.status === 404) {
    return null;
  }

  if (!res.ok) {
    throw new Error(await readApiError(res));
  }

  const json = await res.json();
  if (!json.success) {
    throw new Error('Unable to load DAO dispute status.');
  }

  return json.data as DisputeCase;
}

export async function getDaoLeaderboard(
  authToken?: string,
  limit = 25
): Promise<DaoLeaderboard> {
  const headers: Record<string, string> = {};
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`;
  }

  const res = await fetch(getApiUrl(`/api/dao/leaderboard?limit=${limit}`), {
    cache: 'no-store',
    headers,
  });

  if (res.status === 404) {
    throw new Error('DAO leaderboard endpoint is unavailable. Restart the backend so the new /api/dao/leaderboard route is loaded.');
  }

  if (!res.ok) {
    throw new Error(await readApiError(res));
  }

  const json = await res.json();
  if (!json.success) {
    throw new Error('Unable to load DAO leaderboard.');
  }

  return json.data as DaoLeaderboard;
}

export async function bootstrapDemoDao(authToken: string): Promise<DaoLeaderboard> {
  const res = await fetch(getApiUrl('/api/dao/demo/bootstrap'), {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${authToken}`,
    },
  });

  if (!res.ok) {
    throw new Error(await readApiError(res));
  }

  const json = await res.json();
  if (!json.success || !json.data?.leaderboard) {
    throw new Error('Unable to bootstrap the DAO demo state.');
  }

  return json.data.leaderboard as DaoLeaderboard;
}

export async function promoteCurrentWalletForDemo(
  authToken: string,
  tier: 'expert' | 'intermediate' = 'expert'
): Promise<DaoLeaderboard> {
  const res = await fetch(getApiUrl(`/api/dao/demo/promote-self?tier=${tier}`), {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${authToken}`,
    },
  });

  if (!res.ok) {
    throw new Error(await readApiError(res));
  }

  const json = await res.json();
  if (!json.success || !json.data?.leaderboard) {
    throw new Error('Unable to prepare this wallet for DAO demo voting.');
  }

  return json.data.leaderboard as DaoLeaderboard;
}

export async function getDaoBounties(
  authToken?: string,
  status = 'all',
  limit = 50
): Promise<DaoBountyFeed> {
  const headers: Record<string, string> = {};
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`;
  }

  const res = await fetch(getApiUrl(`/api/dao/bounties?status=${status}&limit=${limit}`), {
    cache: 'no-store',
    headers,
  });

  if (!res.ok) {
    throw new Error(await readApiError(res));
  }

  const json = await res.json();
  if (!json.success || !json.data) {
    throw new Error('Unable to load governance bounties.');
  }

  return json.data as DaoBountyFeed;
}
