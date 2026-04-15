'use client';

import { FormEvent, useEffect, useMemo, useState } from 'react';
import toast from 'react-hot-toast';
import { useWallet } from '@/hooks/useWallet';
import { algodClient } from '@/lib/algorand';
import { readApiError } from '@/lib/api';
import { formatChecklistText } from '@/lib/checklist';
import { buildContractFundingGroup, signAndSendTransactionGroup } from '@/lib/contract-bounty';

interface CreatedBounty {
  bountyId: string;
  escrowAddress: string;
  reward: number;
  requiredFundingAmount: number;
  requiredFundingMicroalgos: number;
  payoutFeeBufferAmount: number;
  escrowMode?: 'account' | 'contract';
  contractAppId?: number;
  contractDeploymentTxId?: string;
  contractBootstrapTxId?: string;
}

interface BountyBlueprintResponse {
  schemaVersion?: string;
  title: string;
  description: string;
  deliverables: string;
  acceptanceCriteria: string;
  requiredSkills: string[];
  complexity: 'low' | 'medium' | 'high';
  estimatedDurationDays: number;
  rewardSuggestion: number;
  deadlineSuggestion: string;
  provider: string;
  summary: string;
  warning?: string;
}

interface BountyDraftPayload {
  title: string;
  description: string;
  deliverables: string;
  acceptanceCriteria: string;
  requiredSkillsText: string;
  complexity: 'low' | 'medium' | 'high';
  estimatedDurationDays: string;
  reward: string;
  deadline: string;
  blueprintSummary: string | null;
  blueprintProvider: string | null;
  hasGeneratedPlan: boolean;
  aiGeneratedFromBrief: boolean;
}

interface BountyDraftResponse {
  title?: string | null;
  description?: string | null;
  deliverables?: string | null;
  acceptanceCriteria?: string | null;
  requiredSkills?: string[] | null;
  complexity?: 'low' | 'medium' | 'high' | null;
  estimatedDurationDays?: number | null;
  reward?: number | null;
  deadline?: string | null;
  blueprintSummary?: string | null;
  blueprintProvider?: string | null;
  hasGeneratedPlan?: boolean | null;
  aiGeneratedFromBrief?: boolean | null;
}

const complexityTone: Record<'low' | 'medium' | 'high', string> = {
  low: 'bg-tertiary-container text-black',
  medium: 'bg-secondary text-black',
  high: 'bg-error text-on-error',
};

const BOUNTY_DRAFT_STORAGE_KEY = 'bountybase.create_bounty_draft';
const MAX_REQUIRED_SKILLS = 12;
const DEFAULT_DEADLINE_TIME = '18:00';

const toLocalDateTimeInputValue = (rawValue?: string | null): string => {
  if (!rawValue) {
    return '';
  }

  if (/^\d{4}-\d{2}-\d{2}$/.test(rawValue)) {
    return `${rawValue}T${DEFAULT_DEADLINE_TIME}`;
  }

  const parsed = new Date(rawValue);
  if (Number.isNaN(parsed.getTime())) {
    return rawValue.slice(0, 16);
  }

  const local = new Date(parsed.getTime() - parsed.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 16);
};

const toApiDeadlineValue = (rawValue: string): string => {
  if (!rawValue) {
    return rawValue;
  }

  const parsed = new Date(rawValue);
  if (Number.isNaN(parsed.getTime())) {
    return rawValue;
  }

  return parsed.toISOString();
};

const getMinimumDeadlineInputValue = (): string => {
  const nextMinute = new Date(Date.now() + 60_000);
  nextMinute.setSeconds(0, 0);
  const local = new Date(nextMinute.getTime() - nextMinute.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 16);
};

const parseRequiredSkills = (input: string): string[] => {
  const seen = new Set<string>();
  const normalized: string[] = [];

  for (const skill of input.split(/[,\n]/)) {
    const cleaned = skill.trim().replace(/\s+/g, ' ').replace(/^[,.\-\s]+|[,.\-\s]+$/g, '');
    if (!cleaned) {
      continue;
    }
    const key = cleaned.toLowerCase();
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    normalized.push(cleaned);
    if (normalized.length >= MAX_REQUIRED_SKILLS) {
      break;
    }
  }

  return normalized;
};

const countUniqueSkills = (input: string): number => {
  const seen = new Set<string>();

  for (const skill of input.split(/[,\n]/)) {
    const cleaned = skill.trim().replace(/\s+/g, ' ').replace(/^[,.\-\s]+|[,.\-\s]+$/g, '');
    if (!cleaned) {
      continue;
    }
    seen.add(cleaned.toLowerCase());
  }

  return seen.size;
};

export function CreateBountyClient() {
  const { address, authToken, connectWallet, getAuthHeaders } = useWallet();

  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [deliverables, setDeliverables] = useState('');
  const [acceptanceCriteria, setAcceptanceCriteria] = useState('');
  const [requiredSkillsText, setRequiredSkillsText] = useState('');
  const [complexity, setComplexity] = useState<'low' | 'medium' | 'high'>('medium');
  const [estimatedDurationDays, setEstimatedDurationDays] = useState('10');
  const [reward, setReward] = useState('1');
  const [deadline, setDeadline] = useState('');
  const [blueprintSummary, setBlueprintSummary] = useState<string | null>(null);
  const [blueprintProvider, setBlueprintProvider] = useState<string | null>(null);
  const [hasGeneratedPlan, setHasGeneratedPlan] = useState(false);
  const [isGenerating, setIsGenerating] = useState(false);
  const [isSavingDraft, setIsSavingDraft] = useState(false);
  const [isCreating, setIsCreating] = useState(false);
  const [isFunding, setIsFunding] = useState(false);
  const [createdBounty, setCreatedBounty] = useState<CreatedBounty | null>(null);
  const [fundingTxId, setFundingTxId] = useState<string | null>(null);

  const rewardValue = Number(reward) || 0;
  const estimatedDurationValue = Number(estimatedDurationDays) || 0;
  const minDateTime = useMemo(() => getMinimumDeadlineInputValue(), []);
  const requiredSkills = parseRequiredSkills(requiredSkillsText);
  const skippedSkillCount = Math.max(0, countUniqueSkills(requiredSkillsText) - requiredSkills.length);
  const canGenerateBlueprint = title.trim().length >= 3 && description.trim().length >= 10;

  const buildDraftPayload = (): BountyDraftPayload => ({
    title,
    description,
    deliverables,
    acceptanceCriteria,
    requiredSkillsText,
    complexity,
    estimatedDurationDays,
    reward,
    deadline,
    blueprintSummary,
    blueprintProvider,
    hasGeneratedPlan,
    aiGeneratedFromBrief: hasGeneratedPlan,
  });

  const applyDraft = (draft: Partial<BountyDraftPayload | BountyDraftResponse>) => {
    const localDraft = draft as Partial<BountyDraftPayload>;
    const serverDraft = draft as Partial<BountyDraftResponse>;

    setTitle((draft.title as string) ?? '');
    setDescription((draft.description as string) ?? '');
    setDeliverables(formatChecklistText((draft.deliverables as string) ?? ''));
    setAcceptanceCriteria(formatChecklistText((draft.acceptanceCriteria as string) ?? ''));
    if (Array.isArray(serverDraft.requiredSkills)) {
      setRequiredSkillsText((serverDraft.requiredSkills || []).join(', '));
    } else {
      setRequiredSkillsText(localDraft.requiredSkillsText ?? '');
    }
    setComplexity(((draft.complexity as 'low' | 'medium' | 'high') ?? 'medium'));
    setEstimatedDurationDays(
      typeof draft.estimatedDurationDays === 'number'
        ? String(draft.estimatedDurationDays)
        : ((draft.estimatedDurationDays as string) ?? '10')
    );
    setReward(
      typeof draft.reward === 'number'
        ? String(draft.reward)
        : ((draft.reward as string) ?? '1')
    );
    setDeadline(toLocalDateTimeInputValue((draft.deadline as string) ?? ''));
    setBlueprintSummary((draft.blueprintSummary as string | null) ?? null);
    setBlueprintProvider((draft.blueprintProvider as string | null) ?? null);
    setHasGeneratedPlan(Boolean(draft.hasGeneratedPlan));
  };

  useEffect(() => {
    try {
      const rawDraft = window.localStorage.getItem(BOUNTY_DRAFT_STORAGE_KEY);
      if (!rawDraft) {
        return;
      }
      const draft = JSON.parse(rawDraft) as Partial<BountyDraftPayload>;
      applyDraft(draft);
    } catch (error) {
      console.warn('Unable to restore bounty draft:', error);
    }
  }, []);

  useEffect(() => {
    if (!authToken || createdBounty) {
      return;
    }

    void (async () => {
      try {
        const response = await fetch('/api/bounty/draft', {
          headers: getAuthHeaders(),
        });
        if (!response.ok) {
          return;
        }
        const payload = await response.json();
        if (payload?.data) {
          applyDraft(payload.data as BountyDraftResponse);
          window.localStorage.setItem(
            BOUNTY_DRAFT_STORAGE_KEY,
            JSON.stringify({
              ...buildDraftPayload(),
              ...payload.data,
              requiredSkillsText: Array.isArray(payload.data.requiredSkills)
                ? payload.data.requiredSkills.join(', ')
                : requiredSkillsText,
            })
          );
        }
      } catch (error) {
        console.warn('Unable to load Supabase bounty draft:', error);
      }
    })();
  }, [authToken, createdBounty]);

  const ensureReadyForProtectedAction = async () => {
    if (!address) {
      await connectWallet();
      return false;
    }

    if (!authToken) {
      toast.error('Wallet authentication is still syncing. Please reconnect and try again.');
      return false;
    }

    return true;
  };

  const applyBlueprint = (blueprint: BountyBlueprintResponse) => {
    setTitle(blueprint.title);
    setDescription(blueprint.description);
    setDeliverables(formatChecklistText(blueprint.deliverables));
    setAcceptanceCriteria(formatChecklistText(blueprint.acceptanceCriteria));
    setRequiredSkillsText(blueprint.requiredSkills.join(', '));
    setComplexity(blueprint.complexity);
    setEstimatedDurationDays(String(blueprint.estimatedDurationDays));
    setReward(String(blueprint.rewardSuggestion));
    setDeadline((currentDeadline) =>
      currentDeadline.trim() ? currentDeadline : toLocalDateTimeInputValue(blueprint.deadlineSuggestion)
    );
    setBlueprintSummary(blueprint.summary);
    setBlueprintProvider(blueprint.provider);
    setHasGeneratedPlan(true);
  };

  const handleGenerateBlueprint = async () => {
    if (!canGenerateBlueprint) {
      toast.error('Add a title and project description first.');
      return;
    }

    const isReady = await ensureReadyForProtectedAction();
    if (!isReady) {
      return;
    }

    setIsGenerating(true);
    const toastId = toast.loading('Generating a project plan from your brief...');

    try {
      const response = await fetch('/api/bounty/generate-blueprint', {
        method: 'POST',
        headers: getAuthHeaders(),
        body: JSON.stringify({
          title,
          description,
        }),
      });

      if (!response.ok) {
        throw new Error(await readApiError(response));
      }

      const payload = await response.json();
      applyBlueprint(payload.data as BountyBlueprintResponse);
      toast.success('Editable bounty plan generated.', { id: toastId });
      if (payload.data?.warning) {
        toast((payload.data.warning as string).slice(0, 180), {
          icon: 'i',
        });
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Unable to generate the project plan.', {
        id: toastId,
      });
    } finally {
      setIsGenerating(false);
    }
  };

  const handleCreate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();

    const isReady = await ensureReadyForProtectedAction();
    if (!isReady) {
      return;
    }

    if (!hasGeneratedPlan) {
      toast.error('Generate the editable project plan first.');
      return;
    }

    setIsCreating(true);
    const toastId = toast.loading('Creating bounty escrow...');

    try {
      const response = await fetch('/api/bounty/create', {
        method: 'POST',
        headers: getAuthHeaders(),
        body: JSON.stringify({
          title,
          description,
          deliverables,
          acceptanceCriteria,
          requiredSkills,
          complexity,
          estimatedDurationDays: estimatedDurationValue || null,
          aiGeneratedFromBrief: true,
          reward: rewardValue,
          deadline: toApiDeadlineValue(deadline),
        }),
      });

      if (!response.ok) {
        throw new Error(await readApiError(response));
      }

      const payload = await response.json();
      setCreatedBounty({
        bountyId: payload.bountyId,
        escrowAddress: payload.escrowAddress,
        reward: payload.reward,
        requiredFundingAmount: payload.requiredFundingAmount,
        requiredFundingMicroalgos: payload.requiredFundingMicroalgos,
        payoutFeeBufferAmount: payload.payoutFeeBufferAmount,
        escrowMode: payload.escrowMode,
        contractAppId: payload.contractAppId,
        contractDeploymentTxId: payload.contractDeploymentTxId,
        contractBootstrapTxId: payload.contractBootstrapTxId,
      });
      setFundingTxId(null);
      window.localStorage.removeItem(BOUNTY_DRAFT_STORAGE_KEY);
      try {
        await fetch('/api/bounty/draft', {
          method: 'DELETE',
          headers: getAuthHeaders(),
        });
      } catch (error) {
        console.warn('Unable to clear Supabase bounty draft after create:', error);
      }
      toast.success('Escrow created. Fund it to open the bounty.', { id: toastId });
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : 'Unable to create bounty right now.',
        { id: toastId }
      );
    } finally {
      setIsCreating(false);
    }
  };

  const confirmFunding = async (txId: string) => {
    if (!createdBounty) {
      throw new Error('No bounty is waiting for funding confirmation.');
    }

    const confirmResponse = await fetch('/api/bounty/confirm', {
      method: 'POST',
      headers: getAuthHeaders(),
      body: JSON.stringify({
        bountyId: createdBounty.bountyId,
        txId,
      }),
    });

    if (!confirmResponse.ok) {
      throw new Error(await readApiError(confirmResponse));
    }

    setFundingTxId(txId);
  };

  const handleFundEscrow = async () => {
    if (!address || !authToken || !createdBounty) {
      return;
    }

    setIsFunding(true);
    const toastId = toast.loading('Preparing ALGO funding transaction...');

    try {
      const suggestedParams = await algodClient.getTransactionParams().do();
      toast.loading('Waiting for on-chain confirmation...', { id: toastId });

      let nextFundingTxId: string;
      if (createdBounty.escrowMode === 'contract') {
        if (!createdBounty.contractAppId) {
          throw new Error('Contract-backed bounty is missing its app ID.');
        }

        const { txns, txIds } = buildContractFundingGroup({
          appId: createdBounty.contractAppId,
          amount: createdBounty.requiredFundingMicroalgos,
          receiver: createdBounty.escrowAddress,
          sender: address,
          suggestedParams,
        });
        await signAndSendTransactionGroup({
          signerAddress: address,
          txns,
          walletMessage: `Fund bounty contract with ${createdBounty.requiredFundingAmount} ALGO`,
        });
        nextFundingTxId = txIds[0];
      } else {
        const fundingTxn = (await import('algosdk')).default.makePaymentTxnWithSuggestedParamsFromObject({
          sender: address,
          receiver: createdBounty.escrowAddress,
          amount: createdBounty.requiredFundingMicroalgos,
          suggestedParams,
        });
        const txIds = await signAndSendTransactionGroup({
          signerAddress: address,
          txns: [fundingTxn],
          walletMessage: `Fund bounty escrow with ${createdBounty.requiredFundingAmount} ALGO`,
        });
        nextFundingTxId = txIds[0];
      }

      setFundingTxId(nextFundingTxId);
      await confirmFunding(nextFundingTxId);
      toast.success('Escrow funded. Your bounty is now open.', { id: toastId });
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : 'Funding failed before backend confirmation. If the payment was sent, retry confirmation below.',
        { id: toastId }
      );
    } finally {
      setIsFunding(false);
    }
  };

  const handleCopyEscrow = async () => {
    if (!createdBounty?.escrowAddress) return;

    try {
      await navigator.clipboard.writeText(createdBounty.escrowAddress);
      toast.success('Escrow address copied.');
    } catch {
      toast.error('Could not copy the escrow address.');
    }
  };

  const handleSaveDraft = () => {
    const draftPayload = buildDraftPayload();
    try {
      window.localStorage.setItem(
        BOUNTY_DRAFT_STORAGE_KEY,
        JSON.stringify(draftPayload)
      );
    } catch (error) {
      console.error('Unable to save bounty draft:', error);
      toast.error('Could not save the bounty draft on this browser.');
      return;
    }

    if (!authToken) {
      toast.success('Bounty draft saved locally.');
      return;
    }

    setIsSavingDraft(true);
    void (async () => {
      try {
        const response = await fetch('/api/bounty/draft', {
          method: 'POST',
          headers: getAuthHeaders(),
          body: JSON.stringify({
            title: draftPayload.title,
            description: draftPayload.description,
            deliverables: draftPayload.deliverables,
            acceptanceCriteria: draftPayload.acceptanceCriteria,
            requiredSkills,
            complexity: draftPayload.complexity,
            estimatedDurationDays: Number(draftPayload.estimatedDurationDays) || null,
            reward: Number(draftPayload.reward) || null,
            deadline: draftPayload.deadline ? toApiDeadlineValue(draftPayload.deadline) : null,
            blueprintSummary: draftPayload.blueprintSummary,
            blueprintProvider: draftPayload.blueprintProvider,
            hasGeneratedPlan: draftPayload.hasGeneratedPlan,
            aiGeneratedFromBrief: draftPayload.aiGeneratedFromBrief,
          }),
        });

        if (!response.ok) {
          throw new Error(await readApiError(response));
        }
        toast.success('Bounty draft saved locally and to Supabase.');
      } catch (error) {
        console.warn('Unable to save Supabase bounty draft:', error);
        toast.success('Saved locally. Supabase draft sync failed.');
      } finally {
        setIsSavingDraft(false);
      }
    })();
  };

  const handleClearDraft = () => {
    window.localStorage.removeItem(BOUNTY_DRAFT_STORAGE_KEY);
    setTitle('');
    setDescription('');
    setDeliverables('');
    setAcceptanceCriteria('');
    setRequiredSkillsText('');
    setComplexity('medium');
    setEstimatedDurationDays('10');
    setReward('1');
    setDeadline('');
    setBlueprintSummary(null);
    setBlueprintProvider(null);
    setHasGeneratedPlan(false);
    if (authToken) {
      void (async () => {
        try {
          await fetch('/api/bounty/draft', {
            method: 'DELETE',
            headers: getAuthHeaders(),
          });
        } catch (error) {
          console.warn('Unable to clear Supabase bounty draft:', error);
        }
      })();
    }
    toast.success('Saved bounty draft cleared.');
  };

  return (
    <>
      <header className="mb-12">
        <h1 className="mb-4 font-headline text-4xl uppercase tracking-tight text-primary-container md:text-6xl">
          Launch New Bounty
        </h1>
        <p className="max-w-3xl text-lg text-on-surface-variant">
          Start with a simple title and project brief. BountyBase will generate a full editable bounty
          plan with suggested reward, deadline, skills, and deliverables before you deploy escrow.
        </p>
      </header>

      <form className="grid grid-cols-1 gap-8 md:grid-cols-12" onSubmit={handleCreate}>
        <div className="space-y-8 md:col-span-8">
          <section className="rounded-xl border-4 border-black bg-surface-container p-8 shadow-[8px_8px_0px_0px_rgba(0,0,0,1)]">
            <div className="mb-6 flex items-center gap-3">
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-secondary font-headline text-sm text-on-secondary">
                01
              </span>
              <h2 className="font-headline text-xl uppercase">Project Intake</h2>
            </div>

            <div className="space-y-6">
              <div>
                <label className="mb-2 block text-sm font-bold uppercase tracking-wider">Bounty Title</label>
                <input
                  className="w-full rounded-lg border-4 border-black bg-surface-container-highest p-4 text-on-surface outline-none transition-shadow placeholder:text-on-surface-variant/40 focus:border-primary-container focus:shadow-[4px_4px_0px_0px_#D1ED96]"
                  placeholder="e.g., Build a bounty analytics dashboard"
                  type="text"
                  minLength={3}
                  maxLength={140}
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                  required
                />
              </div>

              <div>
                <label className="mb-2 block text-sm font-bold uppercase tracking-wider">Project Description</label>
                <textarea
                  className="w-full rounded-lg border-4 border-black bg-surface-container-highest p-4 text-on-surface outline-none transition-shadow placeholder:text-on-surface-variant/40 focus:border-primary-container focus:shadow-[4px_4px_0px_0px_#D1ED96]"
                  placeholder="Describe the product idea, expected outcome, who it is for, and what success should look like..."
                  rows={9}
                  minLength={10}
                  maxLength={5000}
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                  required
                />
              </div>

              <div className="flex flex-wrap gap-4">
                <button
                  type="button"
                  onClick={() => void handleGenerateBlueprint()}
                  disabled={isGenerating || !canGenerateBlueprint}
                  className="rounded-full border-4 border-black bg-primary-container px-8 py-4 font-headline text-lg uppercase text-black shadow-[6px_6px_0px_0px_rgba(0,0,0,1)] transition-all hover:translate-x-[2px] hover:translate-y-[2px] hover:shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] disabled:cursor-not-allowed disabled:opacity-70"
                >
                  {isGenerating ? 'Generating Plan...' : 'Generate Editable Plan'}
                </button>
                <button
                  type="button"
                  onClick={handleSaveDraft}
                  disabled={isSavingDraft}
                  className="rounded-full border-4 border-black bg-white px-6 py-4 font-bold uppercase text-black"
                >
                  {isSavingDraft ? 'Saving Draft...' : 'Save Bounty As Draft'}
                </button>
                {hasGeneratedPlan ? (
                  <button
                    type="button"
                    onClick={() => void handleGenerateBlueprint()}
                    disabled={isGenerating}
                    className="rounded-full border-4 border-primary-container bg-surface px-6 py-4 font-bold uppercase text-primary-container"
                  >
                    Regenerate From Brief
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={handleClearDraft}
                  className="rounded-full border-4 border-black bg-surface px-6 py-4 font-bold uppercase text-on-surface"
                >
                  Clear Draft
                </button>
              </div>
            </div>
          </section>

          {hasGeneratedPlan ? (
            <section className="rounded-xl border-4 border-black bg-surface-container-high p-8 shadow-[8px_8px_0px_0px_rgba(0,0,0,1)]">
              <div className="mb-6 flex items-center gap-3">
                <span className="flex h-8 w-8 items-center justify-center rounded-full bg-primary-container font-headline text-sm text-black">
                  02
                </span>
                <h2 className="font-headline text-xl uppercase">Generated Bounty Plan</h2>
              </div>

              {blueprintSummary ? (
                <div className="mb-6 rounded-2xl border-[3px] border-black bg-surface p-5">
                  <p className="text-[10px] font-black uppercase tracking-widest text-on-surface-variant">
                    Plan Summary • {blueprintProvider?.replace(/_/g, ' ') || 'generated'}
                  </p>
                  <p className="mt-3 text-sm font-semibold leading-7 text-on-surface">
                    {blueprintSummary}
                  </p>
                </div>
              ) : null}

              <div className="grid grid-cols-1 gap-6">
                <div>
                  <label className="mb-2 block text-sm font-bold uppercase tracking-wider">Polished Title</label>
                  <input
                    className="w-full rounded-lg border-4 border-black bg-surface p-4 text-on-surface outline-none focus:border-primary-container"
                    value={title}
                    onChange={(event) => setTitle(event.target.value)}
                    minLength={3}
                    maxLength={140}
                    required
                  />
                </div>

                <div>
                  <label className="mb-2 block text-sm font-bold uppercase tracking-wider">Final Project Description</label>
                  <textarea
                    className="w-full rounded-lg border-4 border-black bg-surface p-4 text-on-surface outline-none focus:border-primary-container"
                    rows={8}
                    value={description}
                    onChange={(event) => setDescription(event.target.value)}
                    minLength={10}
                    maxLength={5000}
                    required
                  />
                </div>

                <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
                  <div>
                    <label className="mb-2 block text-sm font-bold uppercase tracking-wider">Deliverables</label>
                    <textarea
                      className="w-full rounded-lg border-4 border-black bg-surface p-4 text-on-surface outline-none focus:border-primary-container"
                      rows={7}
                      value={deliverables}
                      onChange={(event) => setDeliverables(event.target.value)}
                      minLength={10}
                      maxLength={4000}
                      required
                    />
                  </div>

                  <div>
                    <label className="mb-2 block text-sm font-bold uppercase tracking-wider">Acceptance Criteria</label>
                    <textarea
                      className="w-full rounded-lg border-4 border-black bg-surface p-4 text-on-surface outline-none focus:border-primary-container"
                      rows={7}
                      value={acceptanceCriteria}
                      onChange={(event) => setAcceptanceCriteria(event.target.value)}
                      minLength={10}
                      maxLength={4000}
                      required
                    />
                  </div>
                </div>

                <div>
                  <label className="mb-2 block text-sm font-bold uppercase tracking-wider">Required Skills</label>
                  <textarea
                    className="w-full rounded-lg border-4 border-black bg-surface p-4 text-on-surface outline-none focus:border-primary-container"
                    rows={3}
                    value={requiredSkillsText}
                    onChange={(event) => setRequiredSkillsText(event.target.value)}
                    placeholder="React, TypeScript, Algorand, FastAPI"
                  />
                  <p className="mt-2 text-xs font-bold uppercase tracking-wider text-on-surface-variant">
                    Separate skills with commas or new lines. Up to {MAX_REQUIRED_SKILLS} unique skills will be saved.
                  </p>
                  {skippedSkillCount > 0 ? (
                    <p className="mt-2 text-xs font-bold uppercase tracking-wider text-error">
                      {skippedSkillCount} extra skill{skippedSkillCount === 1 ? '' : 's'} will be ignored.
                    </p>
                  ) : null}
                </div>
              </div>
            </section>
          ) : (
            <section className="rounded-xl border-4 border-dashed border-black bg-surface-container-low p-8">
              <h2 className="font-headline text-2xl uppercase text-primary-fixed">02. Generate The Rest Automatically</h2>
              <p className="mt-4 max-w-2xl text-sm font-semibold leading-7 text-on-surface-variant md:text-base">
                After you describe the project, BountyBase will suggest deliverables, acceptance criteria,
                required skills, complexity, deadline, and reward. You can edit everything before the bounty is created.
              </p>
            </section>
          )}

          {createdBounty ? (
            <section className="rounded-xl border-4 border-black bg-surface-container-high p-8 shadow-[8px_8px_0px_0px_rgba(0,0,0,1)]">
              <div className="mb-4 flex items-center gap-3">
                <span className="flex h-8 w-8 items-center justify-center rounded-full bg-primary-container font-headline text-sm text-black">
                  03
                </span>
                <h2 className="font-headline text-xl uppercase">Escrow Funding</h2>
              </div>

              <p className="mb-6 text-on-surface-variant">
                {createdBounty.escrowMode === 'contract'
                  ? 'The backend deployed and bootstrapped a contract-backed bounty app. Fund the app address with exactly '
                  : 'The backend generated a dedicated escrow account. Fund it with exactly '}
                {createdBounty.requiredFundingAmount} ALGO to move the bounty into the open marketplace.
              </p>

              <div className="mb-6 grid grid-cols-1 gap-4 md:grid-cols-2">
                <div className="rounded-xl border-4 border-black bg-surface p-5">
                  <p className="mb-2 text-xs font-bold uppercase text-on-surface-variant">Winner Reward</p>
                  <p className="font-headline text-2xl text-primary-container">{createdBounty.reward} ALGO</p>
                </div>
                <div className="rounded-xl border-4 border-black bg-surface p-5">
                  <p className="mb-2 text-xs font-bold uppercase text-on-surface-variant">
                    {createdBounty.escrowMode === 'contract' ? 'Contract Reserve' : 'Payout Fee Buffer'}
                  </p>
                  <p className="font-headline text-2xl text-primary-container">
                    {createdBounty.payoutFeeBufferAmount} ALGO
                  </p>
                </div>
              </div>

              <div className="mb-6 rounded-xl border-4 border-black bg-surface p-5">
                <p className="mb-2 text-xs font-bold uppercase text-on-surface-variant">Escrow Address</p>
                <p className="break-all font-mono text-sm">{createdBounty.escrowAddress}</p>
              </div>

              {createdBounty.escrowMode === 'contract' ? (
                <div className="mb-6 space-y-3 rounded-xl border-4 border-black bg-surface p-5">
                  <div>
                    <p className="mb-2 text-xs font-bold uppercase text-on-surface-variant">Escrow Mode</p>
                    <p className="font-headline text-lg text-primary-container">Contract-backed</p>
                  </div>
                  <div>
                    <p className="mb-2 text-xs font-bold uppercase text-on-surface-variant">Contract App ID</p>
                    <p className="break-all font-mono text-sm">{createdBounty.contractAppId}</p>
                  </div>
                </div>
              ) : null}

              <p className="mb-6 text-sm text-on-surface-variant">
                The winner still receives exactly {createdBounty.reward} ALGO. For contract-backed bounties,
                the reserve keeps the app account above Algorand minimum-balance rules during payout and the first submission box.
              </p>

              <div className="flex flex-wrap gap-4">
                <button
                  type="button"
                  onClick={handleFundEscrow}
                  disabled={isFunding}
                  className="rounded-full border-4 border-black bg-primary-container px-8 py-4 font-headline text-lg uppercase text-black shadow-[6px_6px_0px_0px_rgba(0,0,0,1)] transition-all hover:translate-x-[2px] hover:translate-y-[2px] hover:shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] disabled:cursor-not-allowed disabled:opacity-70"
                >
                  {isFunding ? 'Funding Escrow...' : 'Fund With Pera'}
                </button>
                <button
                  type="button"
                  onClick={handleCopyEscrow}
                  className="rounded-full border-4 border-primary-container bg-surface px-6 py-4 font-bold uppercase text-primary-container"
                >
                  Copy Address
                </button>
                {fundingTxId ? (
                  <button
                    type="button"
                    onClick={() => {
                      void (async () => {
                        const toastId = toast.loading('Retrying funding confirmation...');
                        try {
                          await confirmFunding(fundingTxId);
                          toast.success('Funding confirmed with the backend.', { id: toastId });
                        } catch (error) {
                          toast.error(
                            error instanceof Error ? error.message : 'Retry confirmation failed.',
                            { id: toastId }
                          );
                        }
                      })();
                    }}
                    className="rounded-full border-4 border-black bg-secondary px-6 py-4 font-bold uppercase text-black"
                  >
                    Retry Confirmation
                  </button>
                ) : null}
              </div>

              {fundingTxId ? (
                <p className="mt-6 break-all text-sm text-primary-container">Funding transaction: {fundingTxId}</p>
              ) : null}
            </section>
          ) : null}
        </div>

        <aside className="space-y-8 md:col-span-4">
          <section className="relative overflow-hidden rounded-xl border-4 border-black bg-primary-container p-8 text-black shadow-[8px_8px_0px_0px_rgba(0,0,0,1)]">
            <div className="absolute -right-4 -top-4 opacity-10">
              <span className="material-symbols-outlined text-9xl">auto_awesome</span>
            </div>
            <div className="relative z-10">
              <div className="mb-6 flex items-center gap-3">
                <span className="flex h-8 w-8 items-center justify-center rounded-full bg-black font-headline text-sm text-white">
                  A
                </span>
                <h2 className="font-headline text-xl uppercase">Blueprint Status</h2>
              </div>

              <div className="space-y-4">
                <p className="text-sm font-bold uppercase opacity-70">
                  {hasGeneratedPlan ? 'Editable project plan ready' : 'Waiting for your brief'}
                </p>
                <p className="text-sm font-semibold leading-7">
                  {hasGeneratedPlan
                    ? 'You can now tweak every generated field before deploying escrow.'
                    : 'Add a title and project description, then let the app suggest the rest of the bounty structure.'}
                </p>
                {hasGeneratedPlan ? (
                  <span
                    className={`inline-flex rounded-full border-[3px] border-black px-4 py-2 text-xs font-black uppercase tracking-widest ${complexityTone[complexity]}`}
                  >
                    {complexity} complexity
                  </span>
                ) : null}
              </div>
            </div>
          </section>

          <section className="rounded-xl border-4 border-black bg-secondary-container p-8 text-on-secondary-container shadow-[8px_8px_0px_0px_rgba(0,0,0,1)]">
            <div className="mb-6 flex items-center gap-3">
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-black font-headline text-sm text-white">
                03
              </span>
              <h2 className="font-headline text-xl uppercase">Reward And Timeline</h2>
            </div>

            <div className="space-y-5">
              <div>
                <label className="mb-2 block text-xs font-bold uppercase tracking-wider">Reward (ALGO)</label>
                <input
                  className="w-full rounded-lg border-4 border-black bg-black/20 p-4 font-headline text-2xl text-white outline-none"
                  type="number"
                  min="1"
                  step="0.1"
                  value={reward}
                  onChange={(event) => setReward(event.target.value)}
                  required
                />
              </div>

              <div>
                <label className="mb-2 block text-xs font-bold uppercase tracking-wider">Estimated Work Days</label>
                <input
                  className="w-full rounded-lg border-4 border-black bg-black/20 p-3 text-white outline-none"
                  type="number"
                  min="1"
                  max="365"
                  value={estimatedDurationDays}
                  onChange={(event) => setEstimatedDurationDays(event.target.value)}
                />
              </div>

              <div>
                <label className="mb-2 block text-xs font-bold uppercase tracking-wider">Submission Deadline & Time</label>
                <input
                  className="w-full cursor-pointer rounded-lg border-4 border-black bg-black/20 p-3 text-white outline-none"
                  type="datetime-local"
                  min={minDateTime}
                  value={deadline}
                  onChange={(event) => setDeadline(event.target.value)}
                  required
                />
                <p className="mt-2 text-[11px] font-bold uppercase tracking-wider text-white/70">
                  Tip: for judge demos, set this a few minutes ahead.
                </p>
              </div>
            </div>
          </section>

          <section className="rounded-xl border-4 border-black bg-surface-container-high p-8 shadow-[8px_8px_0px_0px_rgba(0,0,0,1)]">
            <div className="mb-6 flex items-center gap-3">
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-secondary font-headline text-sm text-black">
                04
              </span>
              <h2 className="font-headline text-xl uppercase">Quick Preview</h2>
            </div>

            <div className="space-y-5 text-sm">
              <div className="rounded-xl border-[3px] border-black bg-surface p-4">
                <p className="text-[10px] font-black uppercase tracking-widest text-on-surface-variant">Skills</p>
                <div className="mt-3 flex flex-wrap gap-2">
                  {requiredSkills.length ? (
                    requiredSkills.map((skill) => (
                      <span
                        key={skill}
                        className="rounded-full border-[3px] border-black bg-secondary-container px-3 py-1 text-[10px] font-black uppercase text-secondary-fixed"
                      >
                        {skill}
                      </span>
                    ))
                  ) : (
                    <p className="font-semibold text-on-surface-variant">No skill tags generated yet.</p>
                  )}
                </div>
              </div>

              <div className="rounded-xl border-[3px] border-black bg-surface p-4">
                <p className="text-[10px] font-black uppercase tracking-widest text-on-surface-variant">Client Wallet</p>
                <p className="mt-3 font-headline text-sm text-primary-container">
                  {address ? `${address.slice(0, 6)}...${address.slice(-4)}` : 'Not connected'}
                </p>
              </div>
            </div>
          </section>

          <div className="pt-4">
            <button
              type="submit"
              disabled={isCreating || !hasGeneratedPlan}
              className="flex w-full items-center justify-center gap-3 rounded-full border-4 border-black bg-primary-container py-5 font-headline text-xl uppercase text-black shadow-[6px_6px_0px_0px_rgba(0,0,0,1)] transition-all hover:translate-x-[2px] hover:translate-y-[2px] hover:shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] disabled:cursor-not-allowed disabled:opacity-70"
            >
              {isCreating ? 'Deploying Escrow...' : 'Create Bounty'}
              <span className="material-symbols-outlined">rocket_launch</span>
            </button>
            <p className="mt-4 text-center text-xs font-bold uppercase tracking-widest opacity-50">
              {hasGeneratedPlan
                ? address
                  ? 'Blueprint ready for deployment'
                  : 'Connect wallet to continue'
                : 'Generate the project plan first'}
            </p>
          </div>
        </aside>
      </form>
    </>
  );
}
