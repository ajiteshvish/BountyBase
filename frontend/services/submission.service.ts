import { getApiUrl, readJsonIfPresent } from '@/lib/api';
import { Submission, SubmissionDraft } from '@/types/submission';

export async function getSubmissionsForBounty(bountyId: string): Promise<Submission[]> {
  try {
    const res = await fetch(getApiUrl(`/api/submission/get?bountyId=${bountyId}`), { cache: 'no-store' });
    if (!res.ok) return [];
    const json = await readJsonIfPresent<{ success?: boolean; data?: Submission[] }>(res);
    if (!json) return [];
    if (json.success) return json.data as Submission[];
    return [];
  } catch (error) {
    console.error('Error fetching submissions:', error);
    return [];
  }
}

export async function getSubmissionsByUser(
  address: string,
  authToken: string
): Promise<Submission[]> {
  try {
    const res = await fetch(getApiUrl(`/api/submission/get?submitter=${address}`), {
      cache: 'no-store',
      headers: {
        Authorization: `Bearer ${authToken}`,
      },
    });
    if (!res.ok) return [];
    const json = await readJsonIfPresent<{ success?: boolean; data?: Submission[] }>(res);
    if (!json) return [];
    if (json.success) return json.data as Submission[];
    return [];
  } catch (error) {
    console.error('Error fetching user submissions:', error);
    return [];
  }
}

export async function getSubmissionDraft(
  bountyId: string,
  authToken: string
): Promise<SubmissionDraft | null> {
  try {
    const res = await fetch(getApiUrl(`/api/submission/draft?bountyId=${bountyId}`), {
      cache: 'no-store',
      headers: {
        Authorization: `Bearer ${authToken}`,
      },
    });
    if (!res.ok) return null;
    const json = await readJsonIfPresent<{ success?: boolean; data?: SubmissionDraft | null }>(res);
    if (!json?.success) return null;
    return json.data ?? null;
  } catch (error) {
    console.error('Error fetching submission draft:', error);
    return null;
  }
}
