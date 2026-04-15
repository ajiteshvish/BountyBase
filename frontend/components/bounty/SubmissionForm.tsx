'use client';

import React, { useEffect, useState } from 'react';
import toast from 'react-hot-toast';

import { useAuth } from '@/hooks/useAuth';
import { useWallet } from '@/hooks/useWallet';
import { readApiError, readJsonIfPresent } from '@/lib/api';
import { formatAiReviewMode, getAiRecommendationLabel, getAiRecommendationSummary } from '@/lib/ai-review';
import { algodClient } from '@/lib/algorand';
import {
  buildContractMethodGroup,
  getSubmissionBoxReference,
  getSubmissionProofHash,
  signAndSendTransactionGroup,
} from '@/lib/contract-bounty';
import { formatDate } from '@/lib/utils';
import { getSubmissionDraft } from '@/services/submission.service';
import { Bounty } from '@/types/bounty';
import { AiReview } from '@/types/submission';

interface SubmissionFormProps {
  bounty: Bounty;
  onSubmitted: () => void;
}

export const SubmissionForm = ({ bounty, onSubmitted }: SubmissionFormProps) => {
  const { address, authToken, getAuthHeaders } = useWallet();
  const { user, role } = useAuth();
  const [description, setDescription] = useState('');
  const [deliverableUrl, setDeliverableUrl] = useState('');
  const [draftAiReview, setDraftAiReview] = useState<AiReview | null>(null);
  const [draftUpdatedAt, setDraftUpdatedAt] = useState<string | null>(null);
  const [isHydratingDraft, setIsHydratingDraft] = useState(false);
  const [isSavingDraft, setIsSavingDraft] = useState(false);
  const [isFinalizing, setIsFinalizing] = useState(false);

  useEffect(() => {
    let active = true;

    async function hydrateDraft() {
      if (!authToken || !address || !user || role !== 'freelancer') {
        if (active) {
          setDescription('');
          setDeliverableUrl('');
          setDraftAiReview(null);
          setDraftUpdatedAt(null);
        }
        return;
      }

      setIsHydratingDraft(true);
      try {
        const draft = await getSubmissionDraft(bounty.id, authToken);
        if (!active) {
          return;
        }

        if (!draft) {
          setDescription('');
          setDeliverableUrl('');
          setDraftAiReview(null);
          setDraftUpdatedAt(null);
          return;
        }

        setDescription(draft.description || '');
        setDeliverableUrl(draft.proofLink || '');
        setDraftAiReview(draft.aiReview || null);
        setDraftUpdatedAt(draft.updatedAt || draft.submittedAt || null);
      } finally {
        if (active) {
          setIsHydratingDraft(false);
        }
      }
    }

    void hydrateDraft();

    return () => {
      active = false;
    };
  }, [address, authToken, bounty.id, role, user]);

  const canSaveDraft =
    description.trim().length >= 10 &&
    deliverableUrl.trim().length >= 8 &&
    !isSavingDraft &&
    !isFinalizing;

  const handleSaveDraft = async () => {
    if (!address || !authToken) {
      return;
    }

    setIsSavingDraft(true);
    const toastId = toast.loading('Saving draft and running AI review...');

    try {
      const res = await fetch('/api/submission/draft', {
        method: 'POST',
        headers: getAuthHeaders(),
        body: JSON.stringify({
          bountyId: bounty.id,
          description,
          proofLink: deliverableUrl,
        }),
      });

      if (!res.ok) {
        throw new Error(await readApiError(res));
      }

      const payload = await readJsonIfPresent<{
        success?: boolean;
        aiReview?: AiReview | null;
        draft?: { updatedAt?: string | null; submittedAt?: string | null } | null;
        message?: string;
      }>(res);
      if (!payload?.success) {
        throw new Error('Unable to save the submission draft.');
      }

      setDraftAiReview(payload.aiReview || null);
      setDraftUpdatedAt(payload.draft?.updatedAt || payload.draft?.submittedAt || new Date().toISOString());
      toast.success(payload.message || 'Draft saved. AI review updated.', { id: toastId });
    } catch (err: any) {
      toast.error(err.message || 'Unable to save your draft.', { id: toastId });
    } finally {
      setIsSavingDraft(false);
    }
  };

  const handleFinalSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!address || !authToken) {
      return;
    }

    setIsFinalizing(true);
    const toastId = toast.loading('Finalizing your submission...');

    try {
      let txId: string | undefined;
      let recoverExistingOnChainSubmission = false;

      if (bounty.escrowMode === 'contract') {
        if (!bounty.contractAppId) {
          throw new Error('Contract-backed bounty is missing its app ID.');
        }
        const suggestedParams = await algodClient.getTransactionParams().do();
        const proofHash = await getSubmissionProofHash(description, deliverableUrl);
        try {
          const { txns, txIds } = buildContractMethodGroup({
            appId: bounty.contractAppId,
            methodSignature: 'submit_work(byte[])void',
            methodArgs: [proofHash],
            sender: address,
            suggestedParams,
            boxes: [getSubmissionBoxReference(address)],
            appAccounts: [bounty.creator],
          });
          await signAndSendTransactionGroup({
            signerAddress: address,
            txns,
            walletMessage: 'Finalize this submission on the bounty contract',
          });
          txId = txIds[0];
        } catch (error) {
          const message = error instanceof Error ? error.message : 'Contract submission failed.';
          const looksLikeExistingOnChainSubmission =
            message.includes('pc=493') ||
            message.toLowerCase().includes('only one submission per wallet');

          if (!looksLikeExistingOnChainSubmission) {
            throw error;
          }

          recoverExistingOnChainSubmission = true;
        }
      }

      const res = await fetch('/api/submission/submit', {
        method: 'POST',
        headers: getAuthHeaders(),
        body: JSON.stringify({
          bountyId: bounty.id,
          description,
          proofLink: deliverableUrl,
          txId,
        }),
      });

      if (!res.ok) {
        throw new Error(await readApiError(res));
      }

      toast.success(
        recoverExistingOnChainSubmission
          ? 'Recovered your existing on-chain submission and synced the final version to the client review queue.'
          : 'Final submission sent. The client can now review your work.',
        { id: toastId }
      );
      setDescription('');
      setDeliverableUrl('');
      setDraftAiReview(null);
      setDraftUpdatedAt(null);
      onSubmitted();
    } catch (err: any) {
      toast.error(err.message || 'Final submission failed.', { id: toastId });
    } finally {
      setIsFinalizing(false);
    }
  };

  if (!address) {
    return (
      <div className="mt-8 p-6 bg-yellow-50 dark:bg-yellow-900/20 border border-yellow-200 dark:border-yellow-800 rounded-xl text-center">
        <p className="text-yellow-700 dark:text-yellow-400 font-medium">
          Connect your Pera Wallet to prepare a submission draft for this bounty.
        </p>
      </div>
    );
  }

  if (!user) {
    return (
      <div className="mt-8 rounded-2xl border-[3px] border-black bg-surface-container p-5 text-center text-on-surface-variant">
        Sign in with Supabase before saving a draft or finalizing your submission.
      </div>
    );
  }

  if (role !== 'freelancer') {
    return (
      <div className="mt-8 rounded-2xl border-[3px] border-black bg-surface-container p-5 text-center text-on-surface-variant">
        Only freelancer accounts can submit deliverables. Switch your role in the auth workspace if needed.
      </div>
    );
  }

  if (!authToken) {
    return (
      <div className="mt-8 p-6 bg-yellow-50 dark:bg-yellow-900/20 border border-yellow-200 dark:border-yellow-800 rounded-xl text-center">
        <p className="text-yellow-700 dark:text-yellow-400 font-medium">
          Wallet connected, but authentication is still syncing. Reconnect if submission actions stay locked.
        </p>
      </div>
    );
  }

  return (
    <div className="mt-8">
      <div className="mb-4 flex items-center justify-between gap-3">
        <div>
          <h3 className="text-xl font-bold text-gray-900 dark:text-gray-100">Prepare Your Submission</h3>
          <p className="mt-1 text-sm text-gray-600 dark:text-gray-400">
            Save a private draft first, review the AI feedback, then finalize when you are ready for client review.
          </p>
        </div>
        {isHydratingDraft ? (
          <span className="rounded-full border border-gray-300 px-3 py-1 text-xs font-semibold text-gray-600 dark:border-zinc-700 dark:text-gray-300">
            Loading draft...
          </span>
        ) : null}
      </div>

      <form onSubmit={handleFinalSubmit} className="space-y-4 bg-white dark:bg-zinc-900 p-6 rounded-xl border border-gray-200 dark:border-zinc-800">
        <div className="rounded-xl border border-dashed border-blue-300 bg-blue-50 px-4 py-3 text-sm text-blue-800 dark:border-blue-900 dark:bg-blue-950/40 dark:text-blue-200">
          Drafts stay private to you. Only the final submission is sent to the client, and contract-backed bounties only touch Algorand on final submit.
        </div>

        <div>
          <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
            Description of your work
          </label>
          <textarea
            className="w-full px-4 py-3 border border-gray-300 dark:border-zinc-700 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500 bg-white dark:bg-zinc-800 text-gray-900 dark:text-gray-100 min-h-[120px] transition-shadow"
            placeholder="Explain what you built and how it meets the requirements..."
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            required
            disabled={isSavingDraft || isFinalizing}
          />
        </div>

        <div>
          <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
            Deliverable URL
          </label>
          <input
            type="url"
            className="w-full px-4 py-3 border border-gray-300 dark:border-zinc-700 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500 bg-white dark:bg-zinc-800 text-gray-900 dark:text-gray-100 transition-shadow"
            placeholder="https://github.com/your-repo or IPFS link"
            value={deliverableUrl}
            onChange={(e) => setDeliverableUrl(e.target.value)}
            required
            disabled={isSavingDraft || isFinalizing}
          />
        </div>

        {draftAiReview ? (
          <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 dark:border-emerald-900 dark:bg-emerald-950/40">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <p className="text-xs font-black uppercase tracking-wider text-emerald-700 dark:text-emerald-300">
                  {formatAiReviewMode(draftAiReview.reviewMode)}
                </p>
                <h4 className="mt-1 text-lg font-black text-emerald-950 dark:text-emerald-100">
                  {getAiRecommendationLabel(draftAiReview.recommendation)}
                </h4>
                <p className="mt-1 text-sm text-emerald-800 dark:text-emerald-200">
                  {getAiRecommendationSummary(draftAiReview.recommendation)}
                </p>
              </div>
              <div className="rounded-full border border-emerald-300 px-3 py-1 text-xs font-black uppercase text-emerald-700 dark:border-emerald-800 dark:text-emerald-200">
                Confidence {draftAiReview.confidence}
              </div>
            </div>

            <p className="mt-3 text-sm leading-relaxed text-emerald-900 dark:text-emerald-100">
              {draftAiReview.summary}
            </p>

            {draftAiReview.flags?.length ? (
              <div className="mt-3 flex flex-wrap gap-2">
                {draftAiReview.flags.slice(0, 4).map((flag) => (
                  <span
                    key={flag}
                    className="rounded-full border border-emerald-300 bg-white px-3 py-1 text-[11px] font-semibold text-emerald-800 dark:border-emerald-800 dark:bg-zinc-900 dark:text-emerald-200"
                  >
                    {flag}
                  </span>
                ))}
              </div>
            ) : null}

            {draftAiReview.rawResponse?.evidenceFindings?.length ? (
              <div className="mt-4 rounded-xl border border-emerald-200 bg-white/70 p-4 dark:border-emerald-900 dark:bg-zinc-900/60">
                <p className="text-[10px] font-black uppercase tracking-widest text-emerald-700 dark:text-emerald-300">
                  Evidence Found
                </p>
                <ul className="mt-2 space-y-2 text-sm text-emerald-900 dark:text-emerald-100">
                  {draftAiReview.rawResponse.evidenceFindings.slice(0, 4).map((item) => (
                    <li key={item}>- {item}</li>
                  ))}
                </ul>
              </div>
            ) : null}

            {draftAiReview.rawResponse?.missingEvidence?.length ? (
              <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 p-4 dark:border-amber-900 dark:bg-amber-950/30">
                <p className="text-[10px] font-black uppercase tracking-widest text-amber-700 dark:text-amber-300">
                  Missing Evidence
                </p>
                <ul className="mt-2 space-y-2 text-sm text-amber-900 dark:text-amber-100">
                  {draftAiReview.rawResponse.missingEvidence.slice(0, 3).map((item) => (
                    <li key={item}>- {item}</li>
                  ))}
                </ul>
              </div>
            ) : null}

            {draftAiReview.rawResponse?.nextActions?.length ? (
              <div className="mt-4 rounded-xl border border-blue-200 bg-blue-50 p-4 dark:border-blue-900 dark:bg-blue-950/30">
                <p className="text-[10px] font-black uppercase tracking-widest text-blue-700 dark:text-blue-300">
                  How To Improve Next
                </p>
                <ul className="mt-2 space-y-2 text-sm text-blue-900 dark:text-blue-100">
                  {draftAiReview.rawResponse.nextActions.slice(0, 3).map((item) => (
                    <li key={item}>- {item}</li>
                  ))}
                </ul>
              </div>
            ) : null}

            <div className="mt-3 flex flex-wrap gap-4 text-xs font-semibold text-emerald-700 dark:text-emerald-300">
              <span>Relevance {draftAiReview.relevanceScore}</span>
              <span>Completeness {draftAiReview.completenessScore}</span>
              <span>Risk {draftAiReview.riskScore}</span>
              {draftUpdatedAt ? <span>Last saved {formatDate(draftUpdatedAt)}</span> : null}
            </div>
          </div>
        ) : null}

        <div className="grid gap-3 md:grid-cols-2">
          <button
            type="button"
            onClick={() => {
              void handleSaveDraft();
            }}
            disabled={!canSaveDraft}
            className={`w-full py-3 px-4 rounded-lg font-semibold transition-all duration-200 ${
              !canSaveDraft
                ? 'bg-gray-300 text-gray-600 cursor-not-allowed dark:bg-zinc-800 dark:text-zinc-500'
                : 'bg-amber-500 text-black hover:bg-amber-400 hover:shadow-lg active:scale-[0.98]'
            }`}
          >
            {isSavingDraft ? 'Saving Draft...' : 'Save Draft & Run AI Review'}
          </button>

          <button
            type="submit"
            disabled={!canSaveDraft || isFinalizing}
            className={`w-full py-3 px-4 rounded-lg font-semibold text-white transition-all duration-200 ${
              !canSaveDraft || isFinalizing
                ? 'bg-blue-400 cursor-not-allowed'
                : 'bg-blue-600 hover:bg-blue-700 hover:shadow-lg active:scale-[0.98]'
            }`}
          >
            {isFinalizing ? 'Finalizing...' : 'Final Submit To Client'}
          </button>
        </div>
      </form>
    </div>
  );
};
