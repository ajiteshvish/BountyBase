from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from algosdk import encoding, transaction
from fastapi import HTTPException

from app.algorand import algod_client
from app.config import (
    DAO_CREATOR_INACTIVITY_PENALTY_REPUTATION,
    DAO_BOOTSTRAP_EXPERT_COUNT,
    DAO_BOOTSTRAP_EXPERT_REPUTATION,
    DAO_BOOTSTRAP_INTERMEDIATE_REPUTATION,
    DAO_BOOTSTRAP_JUROR_COUNT,
    DAO_DISPUTE_LOSS_PENALTY_REPUTATION,
    DAO_DISPUTE_WIN_REWARD_REPUTATION,
    DAO_EXPERT_MIN_REPUTATION,
    DAO_EXPERT_VOTE_POWER,
    DAO_INITIAL_REPUTATION,
    DAO_INITIAL_TOKENS,
    DAO_INTERMEDIATE_MAX_REPUTATION,
    DAO_INTERMEDIATE_VOTE_POWER,
    DAO_JUROR_ADDRESSES,
    DAO_MAJORITY_REWARD_REPUTATION,
    DAO_MAJORITY_REWARD_TOKENS,
    DAO_MINORITY_PENALTY_REPUTATION,
    DAO_MINORITY_PENALTY_TOKENS,
    DAO_MIN_REPUTATION_TO_VOTE,
    DAO_NEWBIE_MAX_REPUTATION,
    DAO_PARTIAL_WORK_HIGH_REPUTATION,
    DAO_PARTIAL_WORK_HIGH_THRESHOLD,
    DAO_PARTIAL_WORK_HIGH_TOKENS,
    DAO_PARTIAL_WORK_MEDIUM_REPUTATION,
    DAO_PARTIAL_WORK_MEDIUM_THRESHOLD,
    DAO_PARTIAL_WORK_MEDIUM_TOKENS,
    DAO_QUORUM,
    DAO_REVIEW_TIMEOUT_LABEL,
    DAO_REVIEW_TIMEOUT_SECONDS,
    DAO_SUCCESSFUL_PROJECT_REWARD_REPUTATION,
    DAO_TASK_COMPLETION_REWARD_REPUTATION,
)
from app.contract_escrow import execute_contract_dispute_settlement
from app.crypto import decrypt_private_key
from app.db import supabase
from app.time_utils import utc_now

ALGORAND_MIN_TXN_FEE_MICROALGOS = 1_000
APPROVE_SUBMISSION_DECISION = "approve_submission"
REFUND_CREATOR_DECISION = "refund_creator"
SUPPORTED_DISPUTE_DECISIONS = {APPROVE_SUBMISSION_DECISION, REFUND_CREATOR_DECISION}
OPEN_CASE_STATUSES = {"open"}
TERMINAL_CASE_STATUSES = {"resolved", "manual_execution_required"}
MAJORITY_REWARD_EVENT = "correct_vote_reward"
MINORITY_PENALTY_EVENT = "wrong_vote_penalty"
CREATOR_INACTIVITY_EVENT = "creator_inactivity_penalty"
APPROVED_SUBMISSION_EVENT = "approved_submission_reward"
SUCCESSFUL_PROJECT_EVENT = "successful_project_reward"
TASK_COMPLETED_EVENT = "task_completed_reward"
DISPUTE_WIN_EVENT = "dispute_win_reward"
DISPUTE_LOSS_EVENT = "dispute_loss_penalty"
PARTIAL_WORK_EVENT = "partial_work_reward"


@dataclass
class ResolutionResult:
    status: str
    message: str
    resolution_tx_id: str | None = None
    resolution_winner: str | None = None


def get_dao_jurors() -> list[str]:
    if DAO_BOOTSTRAP_JUROR_COUNT == 0:
        return []

    seen: set[str] = set()
    jurors: list[str] = []
    for address in DAO_JUROR_ADDRESSES:
        normalized = address.strip()
        if normalized and encoding.is_valid_address(normalized) and normalized not in seen:
            seen.add(normalized)
            jurors.append(normalized)
    if DAO_BOOTSTRAP_JUROR_COUNT and len(jurors) >= DAO_BOOTSTRAP_JUROR_COUNT:
        return jurors[:DAO_BOOTSTRAP_JUROR_COUNT]

    try:
        creator_rows = (
            supabase.table("bounties")
            .select("creator")
            .order("createdAt", desc=True)
            .limit(50)
            .execute()
            .data
            or []
        )
        submitter_rows = (
            supabase.table("submissions")
            .select("submitter")
            .order("submittedAt", desc=True)
            .limit(50)
            .execute()
            .data
            or []
        )
    except Exception as exc:
        print(f"DAO juror discovery warning: {exc}")
        return jurors

    for row in [*creator_rows, *submitter_rows]:
        normalized = str((row.get("creator") or row.get("submitter") or "")).strip()
        if not normalized or not encoding.is_valid_address(normalized) or normalized in seen:
            continue
        seen.add(normalized)
        jurors.append(normalized)
        if DAO_BOOTSTRAP_JUROR_COUNT and len(jurors) >= DAO_BOOTSTRAP_JUROR_COUNT:
            break
    return jurors


def get_dao_quorum() -> int:
    return max(1, DAO_QUORUM)


def is_juror(address: str | None) -> bool:
    return bool(address and address in get_dao_jurors())


def _get_reputation_level(reputation: int) -> str:
    if reputation <= DAO_NEWBIE_MAX_REPUTATION:
        return "newbie"
    if reputation <= DAO_INTERMEDIATE_MAX_REPUTATION:
        return "intermediate"
    return "expert"


def _demo_seed_profile(address: str, seed_index: int) -> dict:
    if seed_index < DAO_BOOTSTRAP_EXPERT_COUNT:
        reputation = max(DAO_BOOTSTRAP_EXPERT_REPUTATION, 82 - (seed_index * 4))
        governance_tokens = 56 - (seed_index * 6)
        completed_tasks = 7 - seed_index
        successful_submissions = 4 - min(seed_index, 2)
        dispute_wins = 2
        dispute_losses = 0
        total_votes = 6 - seed_index
        majority_votes = 5 - seed_index
        minority_votes = 1
        partial_work_rewards = 1
    else:
        intermediate_index = seed_index - DAO_BOOTSTRAP_EXPERT_COUNT
        reputation = max(DAO_BOOTSTRAP_INTERMEDIATE_REPUTATION, 68 - (intermediate_index * 4))
        governance_tokens = 28 - (intermediate_index * 3)
        completed_tasks = max(1, 4 - intermediate_index)
        successful_submissions = max(0, 2 - intermediate_index)
        dispute_wins = max(0, 1 - (intermediate_index // 2))
        dispute_losses = 1 if intermediate_index == 2 else 0
        total_votes = max(2, 4 - intermediate_index)
        majority_votes = max(1, total_votes - 1)
        minority_votes = max(0, total_votes - majority_votes)
        partial_work_rewards = 1 if intermediate_index < 2 else 0

    return {
        "address": address,
        "reputation": min(100, max(0, reputation)),
        "governanceTokens": max(0, governance_tokens),
        "isSeedJuror": True,
        "successfulSubmissions": max(0, successful_submissions),
        "completedTasks": max(0, completed_tasks),
        "disputeWins": max(0, dispute_wins),
        "disputeLosses": max(0, dispute_losses),
        "creatorRefunds": 0,
        "totalVotes": max(0, total_votes),
        "majorityVotes": max(0, majority_votes),
        "minorityVotes": max(0, minority_votes),
        "partialWorkRewards": max(0, partial_work_rewards),
        "inactivityStrikes": 0,
    }


def _bootstrap_profile_defaults(address: str) -> dict:
    jurors = get_dao_jurors()
    if address not in jurors:
        return {
            "reputation": DAO_INITIAL_REPUTATION,
            "governanceTokens": DAO_INITIAL_TOKENS,
            "isSeedJuror": False,
        }

    juror_index = jurors.index(address)
    reputation = (
        DAO_BOOTSTRAP_EXPERT_REPUTATION
        if juror_index < DAO_BOOTSTRAP_EXPERT_COUNT
        else DAO_BOOTSTRAP_INTERMEDIATE_REPUTATION
    )
    return {
        "reputation": reputation,
        "governanceTokens": DAO_INITIAL_TOKENS,
        "isSeedJuror": True,
    }


def _algo_to_microalgos(amount: Decimal | float | str) -> int:
    try:
        normalized = Decimal(str(amount))
    except InvalidOperation as exc:
        raise HTTPException(status_code=500, detail="Stored reward amount is invalid") from exc
    return int((normalized * Decimal("1000000")).to_integral_value())


def _is_missing_dao_schema_error(exc: Exception) -> bool:
    detail = str(exc)
    return "PGRST205" in detail and (
        "public.dao_profiles" in detail or "public.dao_reward_events" in detail
    )


def _missing_dispute_case_columns(exc: Exception) -> list[str]:
    detail = str(exc)
    if "PGRST204" not in detail:
        return []

    missing_columns: list[str] = []
    for column in ("autoTriggered", "autoTriggeredAt", "resolutionWeight"):
        if f"'{column}'" in detail or f'"{column}"' in detail:
            missing_columns.append(column)
    return missing_columns


def _safe_dispute_case_insert(row: dict) -> dict:
    try:
        response = supabase.table("dispute_cases").insert(row).execute()
    except Exception as exc:
        missing_columns = _missing_dispute_case_columns(exc)
        if not missing_columns:
            raise

        fallback_row = dict(row)
        for column in missing_columns:
            fallback_row.pop(column, None)

        response = supabase.table("dispute_cases").insert(fallback_row).execute()
        result = (response.data or [fallback_row])[0]
        for column in missing_columns:
            if column == "autoTriggered":
                result.setdefault(column, False)
            else:
                result.setdefault(column, None)
        return result

    if not response.data:
        raise HTTPException(status_code=500, detail="Unable to create the DAO dispute case")
    return response.data[0]


def _safe_dispute_case_update(case_id: str, fields: dict) -> dict | None:
    try:
        response = (
            supabase.table("dispute_cases")
            .update(fields)
            .eq("id", case_id)
            .execute()
        )
    except Exception as exc:
        missing_columns = _missing_dispute_case_columns(exc)
        if not missing_columns:
            raise

        fallback_fields = dict(fields)
        for column in missing_columns:
            fallback_fields.pop(column, None)

        if not fallback_fields:
            existing = (
                supabase.table("dispute_cases")
                .select("*")
                .eq("id", case_id)
                .limit(1)
                .execute()
            )
            return (existing.data or [None])[0]

        response = (
            supabase.table("dispute_cases")
            .update(fallback_fields)
            .eq("id", case_id)
            .execute()
        )

        result = (response.data or [fallback_fields])[0]
        for column in missing_columns:
            if column == "autoTriggered":
                result.setdefault(column, False)
            else:
                result.setdefault(column, None)
        return result

    return (response.data or [None])[0]


def _default_dao_profile(address: str) -> dict:
    bootstrap_defaults = _bootstrap_profile_defaults(address)
    return {
        "address": address,
        "reputation": bootstrap_defaults["reputation"],
        "governanceTokens": bootstrap_defaults["governanceTokens"],
        "isSeedJuror": bootstrap_defaults["isSeedJuror"],
        "successfulSubmissions": 0,
        "completedTasks": 0,
        "disputeWins": 0,
        "disputeLosses": 0,
        "creatorRefunds": 0,
        "totalVotes": 0,
        "majorityVotes": 0,
        "minorityVotes": 0,
        "partialWorkRewards": 0,
        "inactivityStrikes": 0,
    }


def _isoformat_timestamp(value: datetime | None = None) -> str:
    return (value or utc_now()).astimezone(timezone.utc).isoformat()


def _parse_iso_timestamp(raw_value: str | None) -> datetime | None:
    if not raw_value:
        return None
    normalized = raw_value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _get_case_votes(case_id: str) -> list[dict]:
    response = (
        supabase.table("dispute_votes")
        .select("*")
        .eq("caseId", case_id)
        .order("createdAt", desc=False)
        .execute()
    )
    return response.data or []


def _get_dao_profile(address: str) -> dict | None:
    response = (
        supabase.table("dao_profiles")
        .select("*")
        .eq("address", address)
        .limit(1)
        .execute()
    )
    if not response.data:
        return None
    return response.data[0]


def get_or_create_dao_profile(address: str) -> dict:
    normalized = address.strip()
    if not normalized:
        raise HTTPException(status_code=400, detail="Wallet address is required")

    try:
        existing = _get_dao_profile(normalized)
    except Exception as exc:
        if _is_missing_dao_schema_error(exc):
            print(f"DAO schema warning while loading profile for {normalized}: {exc}")
            return _default_dao_profile(normalized)
        raise
    if existing:
        if is_juror(normalized) and not existing.get("isSeedJuror"):
            bootstrap_defaults = _bootstrap_profile_defaults(normalized)
            try:
                updated = (
                    supabase.table("dao_profiles")
                    .update(
                        {
                            "isSeedJuror": True,
                            "reputation": max(
                                int(existing.get("reputation") or 0),
                                int(bootstrap_defaults["reputation"]),
                            ),
                        }
                    )
                    .eq("address", normalized)
                    .execute()
                )
                if updated.data:
                    return updated.data[0]
            except Exception as exc:
                if _is_missing_dao_schema_error(exc):
                    print(f"DAO schema warning while updating seed juror flag for {normalized}: {exc}")
                    fallback = dict(existing)
                    fallback["isSeedJuror"] = True
                    fallback["reputation"] = max(
                        int(existing.get("reputation") or 0),
                        int(bootstrap_defaults["reputation"]),
                    )
                    return fallback
                raise
        return existing

    profile_row = {
        "address": normalized,
        **_bootstrap_profile_defaults(normalized),
    }
    try:
        response = supabase.table("dao_profiles").upsert(profile_row, on_conflict="address").execute()
    except Exception as exc:
        if _is_missing_dao_schema_error(exc):
            print(f"DAO schema warning while creating profile for {normalized}: {exc}")
            return _default_dao_profile(normalized)
        raise
    if not response.data:
        fallback = _get_dao_profile(normalized)
        if fallback:
            return fallback
        raise HTTPException(status_code=500, detail="Unable to initialize the DAO profile")
    return response.data[0]


def _get_vote_weight_from_reputation(reputation: int) -> int:
    if reputation < DAO_MIN_REPUTATION_TO_VOTE:
        return 0
    if reputation < DAO_EXPERT_MIN_REPUTATION:
        return DAO_INTERMEDIATE_VOTE_POWER
    return DAO_EXPERT_VOTE_POWER


def _get_vote_weight(profile: dict) -> int:
    return _get_vote_weight_from_reputation(int(profile.get("reputation") or 0))


def serialize_dao_profile(profile: dict | None) -> dict | None:
    if not profile:
        return None
    reputation = int(profile.get("reputation") or 0)
    level = _get_reputation_level(reputation)
    return {
        "address": profile.get("address"),
        "reputation": reputation,
        "reputationLevel": level,
        "governanceTokens": int(profile.get("governanceTokens") or 0),
        "isSeedJuror": bool(profile.get("isSeedJuror")),
        "successfulSubmissions": int(profile.get("successfulSubmissions") or 0),
        "completedTasks": int(profile.get("completedTasks") or 0),
        "disputeWins": int(profile.get("disputeWins") or 0),
        "disputeLosses": int(profile.get("disputeLosses") or 0),
        "creatorRefunds": int(profile.get("creatorRefunds") or 0),
        "totalVotes": int(profile.get("totalVotes") or 0),
        "majorityVotes": int(profile.get("majorityVotes") or 0),
        "minorityVotes": int(profile.get("minorityVotes") or 0),
        "partialWorkRewards": int(profile.get("partialWorkRewards") or 0),
        "inactivityStrikes": int(profile.get("inactivityStrikes") or 0),
        "votePower": _get_vote_weight_from_reputation(reputation),
        "canVote": _get_vote_weight_from_reputation(reputation) > 0,
    }


def seed_demo_dao_profiles(*, reset_existing: bool = False) -> list[dict]:
    seeded_profiles: list[dict] = []
    jurors = get_dao_jurors()

    for index, address in enumerate(jurors[:DAO_BOOTSTRAP_JUROR_COUNT]):
        seed_row = _demo_seed_profile(address, index)
        try:
            existing = _get_dao_profile(address)
            should_replace = reset_existing or not existing
            if existing and not reset_existing:
                should_replace = (
                    int(existing.get("reputation") or 0) < int(seed_row["reputation"])
                    or int(existing.get("governanceTokens") or 0) < int(seed_row["governanceTokens"])
                    or not existing.get("isSeedJuror")
                )

            if should_replace:
                response = (
                    supabase.table("dao_profiles")
                    .upsert(seed_row, on_conflict="address")
                    .execute()
                )
                profile = (response.data or [seed_row])[0]
            else:
                profile = existing
        except Exception as exc:
            if _is_missing_dao_schema_error(exc):
                print(f"DAO schema warning while seeding {address}: {exc}")
                profile = seed_row
            else:
                raise

        seeded_profiles.append(serialize_dao_profile(profile) or serialize_dao_profile(seed_row))

    return [profile for profile in seeded_profiles if profile]


def promote_demo_voter(address: str, *, tier: str = "expert") -> dict:
    normalized = (address or "").strip()
    if not normalized:
        raise HTTPException(status_code=400, detail="Wallet address is required")

    existing = get_or_create_dao_profile(normalized)
    target_tier = "intermediate" if tier == "intermediate" else "expert"

    if target_tier == "expert":
        demo_row = {
            **existing,
            "address": normalized,
            "reputation": max(int(existing.get("reputation") or 0), 85),
            "governanceTokens": max(int(existing.get("governanceTokens") or 0), 40),
            "isSeedJuror": True,
            "completedTasks": max(int(existing.get("completedTasks") or 0), 4),
            "successfulSubmissions": max(int(existing.get("successfulSubmissions") or 0), 2),
            "disputeWins": max(int(existing.get("disputeWins") or 0), 1),
            "totalVotes": max(int(existing.get("totalVotes") or 0), 3),
            "majorityVotes": max(int(existing.get("majorityVotes") or 0), 2),
            "minorityVotes": max(int(existing.get("minorityVotes") or 0), 0),
            "partialWorkRewards": max(int(existing.get("partialWorkRewards") or 0), 1),
            "inactivityStrikes": min(int(existing.get("inactivityStrikes") or 0), 1),
        }
    else:
        demo_row = {
            **existing,
            "address": normalized,
            "reputation": max(int(existing.get("reputation") or 0), 55),
            "governanceTokens": max(int(existing.get("governanceTokens") or 0), 20),
            "completedTasks": max(int(existing.get("completedTasks") or 0), 2),
            "successfulSubmissions": max(int(existing.get("successfulSubmissions") or 0), 1),
            "totalVotes": max(int(existing.get("totalVotes") or 0), 1),
            "majorityVotes": max(int(existing.get("majorityVotes") or 0), 1),
            "minorityVotes": max(int(existing.get("minorityVotes") or 0), 0),
        }

    try:
        response = supabase.table("dao_profiles").upsert(demo_row, on_conflict="address").execute()
        profile = (response.data or [demo_row])[0]
    except Exception as exc:
        if _is_missing_dao_schema_error(exc):
            profile = demo_row
        else:
            raise

    return serialize_dao_profile(profile) or serialize_dao_profile(demo_row) or _default_dao_profile(normalized)


def get_governance_bounty_feed(*, status: str = "all", limit: int = 50) -> list[dict]:
    from app.bounty_status import sync_bounty_state

    safe_limit = max(1, min(limit, 100))
    requested_status = (status or "all").strip().lower()
    allowed_statuses = {"all", "open", "under_review", "disputed", "completed", "refunded", "expired"}
    if requested_status not in allowed_statuses:
        requested_status = "all"

    try:
        response = (
            supabase.table("bounties")
            .select("*")
            .order("createdAt", desc=True)
            .limit(safe_limit)
            .execute()
        )
    except Exception as exc:
        print(f"DAO bounty feed warning: {exc}")
        return []

    rows: list[dict] = []
    for bounty in response.data or []:
        synced = sync_bounty_state(bounty)
        synced_status = (synced.get("status") or "").lower()
        if requested_status != "all" and synced_status != requested_status:
            continue
        if "escrowSecret" in synced:
            synced.pop("escrowSecret", None)
        rows.append(synced)
    return rows


def sync_demo_bounty_states(limit: int = 20) -> list[dict]:
    from app.bounty_status import sync_bounty_state

    try:
        response = (
            supabase.table("bounties")
            .select("*")
            .order("createdAt", desc=True)
            .limit(max(1, min(limit, 50)))
            .execute()
        )
    except Exception as exc:
        print(f"DAO demo sync warning: {exc}")
        return []

    synced_rows: list[dict] = []
    for bounty in response.data or []:
        synced = sync_bounty_state(bounty)
        synced_rows.append(
            {
                "id": synced.get("id"),
                "status": synced.get("status"),
                "deadline": synced.get("deadline"),
                "reviewStartedAt": synced.get("reviewStartedAt"),
                "autoDisputedAt": synced.get("autoDisputedAt"),
                "nextAutoDisputeAt": synced.get("nextAutoDisputeAt"),
            }
        )
    return synced_rows


def get_dao_leaderboard(*, limit: int = 25, current_user: str | None = None) -> dict:
    seeded_profiles = seed_demo_dao_profiles()
    safe_limit = max(1, min(limit, 100))
    try:
        response = (
            supabase.table("dao_profiles")
            .select("*")
            .order("reputation", desc=True)
            .order("governanceTokens", desc=True)
            .order("majorityVotes", desc=True)
            .execute()
        )
    except Exception as exc:
        if _is_missing_dao_schema_error(exc):
            print(f"DAO schema warning while loading leaderboard: {exc}")
            return {
                "leaders": [],
                "currentUserProfile": serialize_dao_profile(
                    _default_dao_profile(current_user)
                ) if current_user else None,
                "seededProfiles": seeded_profiles,
                "bootstrapAddresses": get_dao_jurors(),
                "reviewTimeoutSeconds": DAO_REVIEW_TIMEOUT_SECONDS,
                "reviewTimeoutLabel": DAO_REVIEW_TIMEOUT_LABEL,
                "stats": {
                    "totalProfiles": 0,
                    "newbieCount": 0,
                    "intermediateCount": 0,
                    "expertCount": 0,
                    "eligibleVoters": 0,
                    "seedJurors": len(get_dao_jurors()),
                },
            }
        raise

    profiles = response.data or []
    serialized_profiles = [serialize_dao_profile(profile) for profile in profiles]
    filtered_profiles = [profile for profile in serialized_profiles if profile]

    leaders = []
    for index, profile in enumerate(filtered_profiles[:safe_limit], start=1):
        leaders.append(
            {
                "rank": index,
                **profile,
            }
        )

    newbie_count = sum(1 for profile in filtered_profiles if profile["reputationLevel"] == "newbie")
    intermediate_count = sum(
        1 for profile in filtered_profiles if profile["reputationLevel"] == "intermediate"
    )
    expert_count = sum(1 for profile in filtered_profiles if profile["reputationLevel"] == "expert")
    eligible_voters = sum(1 for profile in filtered_profiles if profile["canVote"])

    current_profile = None
    if current_user:
        current_profile = next(
            (profile for profile in filtered_profiles if profile["address"] == current_user),
            None,
        ) or serialize_dao_profile(get_or_create_dao_profile(current_user))

    return {
        "leaders": leaders,
        "currentUserProfile": current_profile,
        "seededProfiles": seeded_profiles,
        "bootstrapAddresses": get_dao_jurors(),
        "reviewTimeoutSeconds": DAO_REVIEW_TIMEOUT_SECONDS,
        "reviewTimeoutLabel": DAO_REVIEW_TIMEOUT_LABEL,
        "stats": {
            "totalProfiles": len(filtered_profiles),
            "newbieCount": newbie_count,
            "intermediateCount": intermediate_count,
            "expertCount": expert_count,
            "eligibleVoters": eligible_voters,
            "seedJurors": sum(1 for profile in filtered_profiles if profile["isSeedJuror"]),
        },
    }


def _apply_profile_adjustment(
    address: str,
    *,
    token_delta: int = 0,
    reputation_delta: int = 0,
    successful_submissions_delta: int = 0,
    completed_tasks_delta: int = 0,
    dispute_wins_delta: int = 0,
    dispute_losses_delta: int = 0,
    creator_refunds_delta: int = 0,
    total_votes_delta: int = 0,
    majority_votes_delta: int = 0,
    minority_votes_delta: int = 0,
    partial_work_rewards_delta: int = 0,
    inactivity_strikes_delta: int = 0,
    event_type: str | None = None,
    bounty_id: str | None = None,
    case_id: str | None = None,
    submission_id: str | None = None,
    metadata: dict | None = None,
) -> dict:
    profile = get_or_create_dao_profile(address)
    updated_fields = {
        "reputation": max(0, int(profile.get("reputation") or 0) + reputation_delta),
        "governanceTokens": max(0, int(profile.get("governanceTokens") or 0) + token_delta),
        "isSeedJuror": bool(profile.get("isSeedJuror")) or is_juror(address),
        "successfulSubmissions": max(
            0, int(profile.get("successfulSubmissions") or 0) + successful_submissions_delta
        ),
        "completedTasks": max(0, int(profile.get("completedTasks") or 0) + completed_tasks_delta),
        "disputeWins": max(0, int(profile.get("disputeWins") or 0) + dispute_wins_delta),
        "disputeLosses": max(0, int(profile.get("disputeLosses") or 0) + dispute_losses_delta),
        "creatorRefunds": max(0, int(profile.get("creatorRefunds") or 0) + creator_refunds_delta),
        "totalVotes": max(0, int(profile.get("totalVotes") or 0) + total_votes_delta),
        "majorityVotes": max(0, int(profile.get("majorityVotes") or 0) + majority_votes_delta),
        "minorityVotes": max(0, int(profile.get("minorityVotes") or 0) + minority_votes_delta),
        "partialWorkRewards": max(
            0, int(profile.get("partialWorkRewards") or 0) + partial_work_rewards_delta
        ),
        "inactivityStrikes": max(
            0, int(profile.get("inactivityStrikes") or 0) + inactivity_strikes_delta
        ),
    }
    try:
        response = (
            supabase.table("dao_profiles")
            .update(updated_fields)
            .eq("address", address)
            .execute()
        )
    except Exception as exc:
        if _is_missing_dao_schema_error(exc):
            print(f"DAO schema warning while updating profile for {address}: {exc}")
            fallback = dict(profile)
            fallback.update(updated_fields)
            return fallback
        raise
    if not response.data:
        raise HTTPException(status_code=500, detail="Unable to update the DAO profile")

    if event_type:
        try:
            supabase.table("dao_reward_events").insert(
                {
                    "address": address,
                    "bountyId": bounty_id,
                    "caseId": case_id,
                    "submissionId": submission_id,
                    "eventType": event_type,
                    "tokenDelta": token_delta,
                    "reputationDelta": reputation_delta,
                    "metadata": metadata or {},
                }
            ).execute()
        except Exception as exc:
            if _is_missing_dao_schema_error(exc):
                print(f"DAO schema warning while writing reward event for {address}: {exc}")
            else:
                raise

    return response.data[0]


def _reward_event_exists(
    *,
    address: str,
    event_type: str,
    bounty_id: str | None = None,
    case_id: str | None = None,
    submission_id: str | None = None,
) -> bool:
    try:
        query = (
            supabase.table("dao_reward_events")
            .select("id")
            .eq("address", address)
            .eq("eventType", event_type)
        )
        if bounty_id:
            query = query.eq("bountyId", bounty_id)
        if case_id:
            query = query.eq("caseId", case_id)
        if submission_id:
            query = query.eq("submissionId", submission_id)
        response = query.limit(1).execute()
    except Exception as exc:
        if _is_missing_dao_schema_error(exc):
            print(f"DAO schema warning while checking reward event for {address}: {exc}")
            return False
        raise
    return bool(response.data)


def _get_submission_rows(submission_ids: set[str]) -> dict[str, dict]:
    if not submission_ids:
        return {}

    response = (
        supabase.table("submissions")
        .select("id, bountyId, submitter, status")
        .in_("id", list(submission_ids))
        .execute()
    )
    return {
        row["id"]: row
        for row in (response.data or [])
        if row.get("id")
    }


def _get_submission_ai_reviews(submission_ids: set[str]) -> dict[str, dict]:
    if not submission_ids:
        return {}

    response = (
        supabase.table("ai_reviews")
        .select("*")
        .in_("submissionId", list(submission_ids))
        .execute()
    )
    return {
        row["submissionId"]: row
        for row in (response.data or [])
        if row.get("submissionId")
    }


def _submission_owner_map(submission_ids: set[str]) -> dict[str, str]:
    if not submission_ids:
        return {}

    response = (
        supabase.table("submissions")
        .select("id, submitter")
        .in_("id", list(submission_ids))
        .execute()
    )
    return {
        row["id"]: row.get("submitter")
        for row in (response.data or [])
        if row.get("id") and row.get("submitter")
    }


def _build_tallies(votes: list[dict]) -> list[dict]:
    grouped: dict[tuple[str, str | None], dict] = {}
    for vote in votes:
        key = (vote["decision"], vote.get("submissionId"))
        entry = grouped.setdefault(
            key,
            {
                "decision": vote["decision"],
                "submissionId": vote.get("submissionId"),
                "voteCount": 0,
                "totalWeight": 0,
            },
        )
        entry["voteCount"] += 1
        entry["totalWeight"] += int(vote.get("voteWeight") or 0)

    tallies = list(grouped.values())
    tallies.sort(
        key=lambda item: (
            -item["totalWeight"],
            -item["voteCount"],
            item["decision"],
            item.get("submissionId") or "",
        )
    )
    return tallies


def get_dispute_case(bounty_id: str) -> dict | None:
    response = (
        supabase.table("dispute_cases")
        .select("*")
        .eq("bountyId", bounty_id)
        .limit(1)
        .execute()
    )
    if not response.data:
        return None
    return response.data[0]


def ensure_dispute_case(
    bounty: dict,
    created_by: str,
    *,
    auto_triggered: bool = False,
    auto_triggered_at: str | None = None,
) -> dict:
    existing = get_dispute_case(str(bounty["id"]))
    if existing:
        if auto_triggered and not existing.get("autoTriggered"):
            updated_case = _safe_dispute_case_update(
                existing["id"],
                {
                    "autoTriggered": True,
                    "autoTriggeredAt": auto_triggered_at or _isoformat_timestamp(),
                },
            )
            if updated_case:
                existing = updated_case
        return existing

    row = {
        "bountyId": bounty["id"],
        "status": "open",
        "quorum": get_dao_quorum(),
        "eligibleJurors": get_dao_jurors(),
        "createdBy": created_by,
        "autoTriggered": auto_triggered,
        "autoTriggeredAt": auto_triggered_at if auto_triggered else None,
    }
    created_case = _safe_dispute_case_insert(row)
    if auto_triggered and DAO_CREATOR_INACTIVITY_PENALTY_REPUTATION > 0:
        _apply_profile_adjustment(
            bounty["creator"],
            reputation_delta=-DAO_CREATOR_INACTIVITY_PENALTY_REPUTATION,
            inactivity_strikes_delta=1,
            event_type=CREATOR_INACTIVITY_EVENT,
            bounty_id=bounty["id"],
            case_id=created_case["id"],
            metadata={
                "reason": "creator_review_timeout",
                "reviewStartedAt": bounty.get("reviewStartedAt"),
                "autoTriggeredAt": row["autoTriggeredAt"],
            },
        )
    return created_case


def record_submission_success(
    submitter: str,
    bounty_id: str,
    submission_id: str,
    *,
    source: str,
) -> dict:
    profile = get_or_create_dao_profile(submitter)

    if not _reward_event_exists(
        address=submitter,
        event_type=SUCCESSFUL_PROJECT_EVENT,
        bounty_id=bounty_id,
        submission_id=submission_id,
    ):
        profile = _apply_profile_adjustment(
            submitter,
            reputation_delta=DAO_SUCCESSFUL_PROJECT_REWARD_REPUTATION,
            successful_submissions_delta=1,
            event_type=SUCCESSFUL_PROJECT_EVENT,
            bounty_id=bounty_id,
            submission_id=submission_id,
            metadata={"source": source},
        )

    if not _reward_event_exists(
        address=submitter,
        event_type=TASK_COMPLETED_EVENT,
        bounty_id=bounty_id,
        submission_id=submission_id,
    ):
        profile = _apply_profile_adjustment(
            submitter,
            reputation_delta=DAO_TASK_COMPLETION_REWARD_REPUTATION,
            completed_tasks_delta=1,
            event_type=TASK_COMPLETED_EVENT,
            bounty_id=bounty_id,
            submission_id=submission_id,
            metadata={"source": source},
        )

    if "dao_verdict" in source and not _reward_event_exists(
        address=submitter,
        event_type=DISPUTE_WIN_EVENT,
        bounty_id=bounty_id,
        submission_id=submission_id,
    ):
        profile = _apply_profile_adjustment(
            submitter,
            reputation_delta=DAO_DISPUTE_WIN_REWARD_REPUTATION,
            dispute_wins_delta=1,
            event_type=DISPUTE_WIN_EVENT,
            bounty_id=bounty_id,
            submission_id=submission_id,
            metadata={"source": source},
        )

    partial_reward = record_partial_work_reward(
        submitter=submitter,
        bounty_id=bounty_id,
        submission_id=submission_id,
        source=source,
    )
    if partial_reward:
        profile = partial_reward

    return profile


def record_partial_work_reward(
    *,
    submitter: str,
    bounty_id: str,
    submission_id: str,
    source: str,
) -> dict | None:
    if _reward_event_exists(
        address=submitter,
        event_type=PARTIAL_WORK_EVENT,
        bounty_id=bounty_id,
        submission_id=submission_id,
    ):
        return get_or_create_dao_profile(submitter)

    ai_reviews = _get_submission_ai_reviews({submission_id})
    ai_review = ai_reviews.get(submission_id)
    if not ai_review:
        return None

    completeness_score = int(ai_review.get("completenessScore") or 0)
    if completeness_score >= DAO_PARTIAL_WORK_HIGH_THRESHOLD:
        token_delta = DAO_PARTIAL_WORK_HIGH_TOKENS
        reputation_delta = DAO_PARTIAL_WORK_HIGH_REPUTATION
        tier = "high"
    elif completeness_score >= DAO_PARTIAL_WORK_MEDIUM_THRESHOLD:
        token_delta = DAO_PARTIAL_WORK_MEDIUM_TOKENS
        reputation_delta = DAO_PARTIAL_WORK_MEDIUM_REPUTATION
        tier = "medium"
    else:
        return None

    return _apply_profile_adjustment(
        submitter,
        token_delta=token_delta,
        reputation_delta=reputation_delta,
        partial_work_rewards_delta=1,
        event_type=PARTIAL_WORK_EVENT,
        bounty_id=bounty_id,
        submission_id=submission_id,
        metadata={
            "source": source,
            "tier": tier,
            "completenessScore": completeness_score,
        },
    )


def record_submission_dispute_loss(
    *,
    submitter: str,
    bounty_id: str,
    submission_id: str,
    case_id: str,
    source: str,
) -> dict:
    profile = get_or_create_dao_profile(submitter)

    if not _reward_event_exists(
        address=submitter,
        event_type=DISPUTE_LOSS_EVENT,
        bounty_id=bounty_id,
        case_id=case_id,
        submission_id=submission_id,
    ):
        profile = _apply_profile_adjustment(
            submitter,
            reputation_delta=-DAO_DISPUTE_LOSS_PENALTY_REPUTATION,
            dispute_losses_delta=1,
            event_type=DISPUTE_LOSS_EVENT,
            bounty_id=bounty_id,
            case_id=case_id,
            submission_id=submission_id,
            metadata={"source": source},
        )

    partial_reward = record_partial_work_reward(
        submitter=submitter,
        bounty_id=bounty_id,
        submission_id=submission_id,
        source=source,
    )
    if partial_reward:
        profile = partial_reward

    return profile


def serialize_dispute_case(case: dict, bounty: dict, current_user: str | None = None) -> dict:
    votes = _get_case_votes(case["id"])
    tallies = _build_tallies(votes)
    total_vote_weight = sum(int(vote.get("voteWeight") or 0) for vote in votes)

    vote_submission_ids = {
        vote.get("submissionId")
        for vote in votes
        if vote.get("decision") == APPROVE_SUBMISSION_DECISION and vote.get("submissionId")
    }
    if case.get("resolutionSubmissionId"):
        vote_submission_ids.add(case.get("resolutionSubmissionId"))
    submission_winners = _submission_owner_map({submission_id for submission_id in vote_submission_ids if submission_id})

    for tally in tallies:
        submission_id = tally.get("submissionId")
        if submission_id:
            tally["winnerAddress"] = submission_winners.get(submission_id)

    current_vote = next((vote for vote in votes if current_user and vote.get("juror") == current_user), None)
    current_profile = get_or_create_dao_profile(current_user) if current_user else None
    eligible_jurors = case.get("eligibleJurors") or []

    return {
        "id": case["id"],
        "bountyId": case["bountyId"],
        "status": case.get("status") or "open",
        "quorum": int(case.get("quorum") or get_dao_quorum()),
        "eligibleJurors": eligible_jurors,
        "isJuror": bool(current_user and current_user in eligible_jurors),
        "canVote": bool(current_profile and _get_vote_weight(current_profile) > 0),
        "minimumReputationToVote": DAO_MIN_REPUTATION_TO_VOTE,
        "currentUserProfile": serialize_dao_profile(current_profile),
        "currentUserVote": current_vote,
        "voteCount": len(votes),
        "totalVoteWeight": total_vote_weight,
        "votes": votes,
        "tallies": tallies,
        "resolution": case.get("resolution"),
        "resolutionSubmissionId": case.get("resolutionSubmissionId"),
        "resolutionWinner": case.get("resolutionWinner")
        or submission_winners.get(case.get("resolutionSubmissionId")),
        "resolutionTxId": case.get("resolutionTxId"),
        "resolutionWeight": case.get("resolutionWeight"),
        "resolvedAt": case.get("resolvedAt"),
        "autoTriggered": bool(case.get("autoTriggered")),
        "autoTriggeredAt": case.get("autoTriggeredAt"),
        "escrowMode": bounty.get("escrowMode") or "account",
        "reviewTimeoutSeconds": DAO_REVIEW_TIMEOUT_SECONDS,
        "reviewTimeoutLabel": DAO_REVIEW_TIMEOUT_LABEL,
        "nextAutoDisputeAt": bounty.get("nextAutoDisputeAt"),
        "rewardPolicy": {
            "correctVoteRewardTokens": DAO_MAJORITY_REWARD_TOKENS,
            "correctVoteRewardReputation": DAO_MAJORITY_REWARD_REPUTATION,
            "wrongVotePenaltyTokens": DAO_MINORITY_PENALTY_TOKENS,
            "wrongVotePenaltyReputation": DAO_MINORITY_PENALTY_REPUTATION,
            "partialWorkMediumThreshold": DAO_PARTIAL_WORK_MEDIUM_THRESHOLD,
            "partialWorkHighThreshold": DAO_PARTIAL_WORK_HIGH_THRESHOLD,
            "partialWorkMediumTokens": DAO_PARTIAL_WORK_MEDIUM_TOKENS,
            "partialWorkMediumReputation": DAO_PARTIAL_WORK_MEDIUM_REPUTATION,
            "partialWorkHighTokens": DAO_PARTIAL_WORK_HIGH_TOKENS,
            "partialWorkHighReputation": DAO_PARTIAL_WORK_HIGH_REPUTATION,
        },
    }


def _resolve_account_approval(bounty: dict, submission: dict) -> str:
    escrow_secret_encrypted = bounty.get("escrowSecret")
    if not escrow_secret_encrypted or escrow_secret_encrypted == "CONTRACT_MANAGED":
        raise HTTPException(status_code=500, detail="This bounty does not have an account-managed escrow secret")

    private_key = decrypt_private_key(escrow_secret_encrypted)
    params = algod_client.suggested_params()
    params.flat_fee = True
    params.fee = ALGORAND_MIN_TXN_FEE_MICROALGOS

    unsigned_txn = transaction.PaymentTxn(
        sender=bounty["escrowAddress"],
        sp=params,
        receiver=submission["submitter"],
        amt=_algo_to_microalgos(bounty["reward"]),
        close_remainder_to=bounty["creator"],
    )
    signed_txn = unsigned_txn.sign(private_key)
    tx_id = algod_client.send_transaction(signed_txn)
    transaction.wait_for_confirmation(algod_client, tx_id, 8)
    return tx_id


def _resolve_account_refund(bounty: dict) -> str:
    escrow_secret_encrypted = bounty.get("escrowSecret")
    if not escrow_secret_encrypted or escrow_secret_encrypted == "CONTRACT_MANAGED":
        raise HTTPException(status_code=500, detail="This bounty does not have an account-managed escrow secret")

    private_key = decrypt_private_key(escrow_secret_encrypted)
    params = algod_client.suggested_params()
    params.flat_fee = True
    params.fee = ALGORAND_MIN_TXN_FEE_MICROALGOS

    unsigned_txn = transaction.PaymentTxn(
        sender=bounty["escrowAddress"],
        sp=params,
        receiver=bounty["creator"],
        amt=0,
        close_remainder_to=bounty["creator"],
    )
    signed_txn = unsigned_txn.sign(private_key)
    tx_id = algod_client.send_transaction(signed_txn)
    transaction.wait_for_confirmation(algod_client, tx_id, 8)
    return tx_id


def _settle_voter_incentives(
    *,
    bounty: dict,
    case: dict,
    votes: list[dict],
    winning_decision: str,
    winning_submission_id: str | None,
) -> None:
    for vote in votes:
        is_majority_vote = (
            vote.get("decision") == winning_decision
            and (vote.get("submissionId") or None) == (winning_submission_id or None)
        )
        if is_majority_vote:
            _apply_profile_adjustment(
                vote["juror"],
                token_delta=DAO_MAJORITY_REWARD_TOKENS,
                reputation_delta=DAO_MAJORITY_REWARD_REPUTATION,
                total_votes_delta=1,
                majority_votes_delta=1,
                event_type=MAJORITY_REWARD_EVENT,
                bounty_id=bounty["id"],
                case_id=case["id"],
                submission_id=winning_submission_id,
                metadata={
                    "decision": winning_decision,
                    "voteWeight": int(vote.get("voteWeight") or 0),
                },
            )
            continue

        _apply_profile_adjustment(
            vote["juror"],
            token_delta=-DAO_MINORITY_PENALTY_TOKENS,
            reputation_delta=-DAO_MINORITY_PENALTY_REPUTATION,
            total_votes_delta=1,
            minority_votes_delta=1,
            event_type=MINORITY_PENALTY_EVENT,
            bounty_id=bounty["id"],
            case_id=case["id"],
            submission_id=vote.get("submissionId"),
            metadata={
                "decision": vote.get("decision"),
                "voteWeight": int(vote.get("voteWeight") or 0),
                "winningDecision": winning_decision,
            },
        )


def _resolve_quorum(
    case: dict,
    bounty: dict,
    decision: str,
    submission_id: str | None,
    *,
    resolution_weight: int,
    votes: list[dict],
) -> ResolutionResult:
    resolved_at = _isoformat_timestamp()
    winner_address = None
    dispute_losing_submissions: list[dict] = []

    if decision == APPROVE_SUBMISSION_DECISION and submission_id:
        submission_res = (
            supabase.table("submissions")
            .select("*")
            .eq("id", submission_id)
            .limit(1)
            .execute()
        )
        if not submission_res.data:
            raise HTTPException(status_code=404, detail="Selected submission was not found")
        submission = submission_res.data[0]
        if submission.get("bountyId") != bounty["id"]:
            raise HTTPException(status_code=400, detail="The selected submission does not belong to this bounty")
        winner_address = submission.get("submitter")
    else:
        submission = None
        losing_res = (
            supabase.table("submissions")
            .select("id, submitter, status")
            .eq("bountyId", bounty["id"])
            .eq("status", "pending")
            .execute()
        )
        dispute_losing_submissions = losing_res.data or []

    if bounty.get("escrowMode") == "contract":
        contract_app_id = bounty.get("contractAppId")
        if not contract_app_id:
            raise HTTPException(status_code=500, detail="Contract-backed bounty is missing its contractAppId")

        payout_tx_id = execute_contract_dispute_settlement(
            app_id=int(contract_app_id),
            creator_address=str(bounty["creator"]),
            reward_microalgos=_algo_to_microalgos(bounty["reward"]),
            winner_address=winner_address,
        )

        if decision == APPROVE_SUBMISSION_DECISION and winner_address and submission_id:
            supabase.table("bounties").update(
                {
                    "status": "completed",
                    "winner": winner_address,
                    "winnerSubmissionId": submission_id,
                    "payoutTxId": payout_tx_id,
                }
            ).eq("id", bounty["id"]).execute()
            supabase.table("submissions").update({"status": "approved"}).eq("id", submission_id).execute()
            (
                supabase.table("submissions")
                .update({"status": "rejected"})
                .eq("bountyId", bounty["id"])
                .eq("status", "pending")
                .neq("id", submission_id)
                .execute()
            )
            record_submission_success(
                winner_address,
                str(bounty["id"]),
                submission_id,
                source="dao_verdict_contract_settled",
            )
        else:
            (
                supabase.table("submissions")
                .update({"status": "rejected"})
                .eq("bountyId", bounty["id"])
                .eq("status", "pending")
                .execute()
            )
            supabase.table("bounties").update(
                {
                    "status": "refunded",
                    "payoutTxId": payout_tx_id,
                }
            ).eq("id", bounty["id"]).execute()
            _apply_profile_adjustment(bounty["creator"], creator_refunds_delta=1)
            for losing_submission in dispute_losing_submissions:
                if losing_submission.get("submitter") and losing_submission.get("id"):
                    record_submission_dispute_loss(
                        submitter=str(losing_submission["submitter"]),
                        bounty_id=str(bounty["id"]),
                        submission_id=str(losing_submission["id"]),
                        case_id=str(case["id"]),
                        source="dao_verdict_refund_contract",
                    )

        _safe_dispute_case_update(
            case["id"],
            {
                "status": "resolved",
                "resolution": decision,
                "resolutionSubmissionId": submission_id,
                "resolutionWinner": winner_address,
                "resolutionTxId": payout_tx_id,
                "resolvedAt": resolved_at,
                "resolutionWeight": resolution_weight,
            },
        )

        _settle_voter_incentives(
            bounty=bounty,
            case=case,
            votes=votes,
            winning_decision=decision,
            winning_submission_id=submission_id,
        )

        return ResolutionResult(
            status="resolved",
            message=(
                "Weighted DAO quorum finalized the contract dispute on-chain and executed the payout outcome."
            ),
            resolution_tx_id=payout_tx_id,
            resolution_winner=winner_address,
        )

    if decision == APPROVE_SUBMISSION_DECISION:
        if not submission or not submission_id:
            raise HTTPException(status_code=400, detail="A submission must be selected for approval votes")

        tx_id = _resolve_account_approval(bounty, submission)
        supabase.table("bounties").update(
            {
                "status": "completed",
                "winner": submission["submitter"],
                "winnerSubmissionId": submission_id,
                "payoutTxId": tx_id,
            }
        ).eq("id", bounty["id"]).execute()
        supabase.table("submissions").update({"status": "approved"}).eq("id", submission_id).execute()
        (
            supabase.table("submissions")
            .update({"status": "rejected"})
            .eq("bountyId", bounty["id"])
            .eq("status", "pending")
            .neq("id", submission_id)
            .execute()
        )
        _safe_dispute_case_update(
            case["id"],
            {
                "status": "resolved",
                "resolution": decision,
                "resolutionSubmissionId": submission_id,
                "resolutionWinner": submission["submitter"],
                "resolutionTxId": tx_id,
                "resolvedAt": resolved_at,
                "resolutionWeight": resolution_weight,
            },
        )

        record_submission_success(
            submission["submitter"],
            str(bounty["id"]),
            submission_id,
            source="dao_verdict_account_settled",
        )
        _settle_voter_incentives(
            bounty=bounty,
            case=case,
            votes=votes,
            winning_decision=decision,
            winning_submission_id=submission_id,
        )
        return ResolutionResult(
            status="resolved",
            message="Weighted DAO quorum approved a freelancer submission and escrow was released.",
            resolution_tx_id=tx_id,
            resolution_winner=submission["submitter"],
        )

    tx_id = _resolve_account_refund(bounty)
    (
        supabase.table("submissions")
        .update({"status": "rejected"})
        .eq("bountyId", bounty["id"])
        .eq("status", "pending")
        .execute()
    )
    supabase.table("bounties").update(
        {
            "status": "refunded",
            "payoutTxId": tx_id,
        }
    ).eq("id", bounty["id"]).execute()
    _safe_dispute_case_update(
        case["id"],
        {
            "status": "resolved",
            "resolution": decision,
            "resolutionTxId": tx_id,
            "resolvedAt": resolved_at,
            "resolutionWeight": resolution_weight,
        },
    )
    _apply_profile_adjustment(bounty["creator"], creator_refunds_delta=1)
    for losing_submission in dispute_losing_submissions:
        if losing_submission.get("submitter") and losing_submission.get("id"):
            record_submission_dispute_loss(
                submitter=str(losing_submission["submitter"]),
                bounty_id=str(bounty["id"]),
                submission_id=str(losing_submission["id"]),
                case_id=str(case["id"]),
                source="dao_verdict_refund_account",
            )
    _settle_voter_incentives(
        bounty=bounty,
        case=case,
        votes=votes,
        winning_decision=decision,
        winning_submission_id=None,
    )
    return ResolutionResult(
        status="resolved",
        message="Weighted DAO quorum refunded the creator and closed the escrow account.",
        resolution_tx_id=tx_id,
    )


def cast_juror_vote(
    bounty: dict,
    current_user: str,
    decision: str,
    submission_id: str | None = None,
) -> dict:
    if decision not in SUPPORTED_DISPUTE_DECISIONS:
        raise HTTPException(status_code=400, detail="Unsupported DAO vote decision")

    voter_profile = get_or_create_dao_profile(current_user)
    vote_weight = _get_vote_weight(voter_profile)
    if vote_weight <= 0:
        raise HTTPException(
            status_code=403,
            detail=(
                f"Only wallets with at least {DAO_MIN_REPUTATION_TO_VOTE} DAO reputation "
                "can vote on disputes."
            ),
        )

    if bounty.get("status") != "disputed":
        raise HTTPException(status_code=400, detail="DAO voting is only available once a bounty is disputed")

    if decision == APPROVE_SUBMISSION_DECISION:
        if not submission_id:
            raise HTTPException(status_code=400, detail="Choose a submission to approve before voting")
        submission_res = (
            supabase.table("submissions")
            .select("id, bountyId, submitter, status")
            .eq("id", submission_id)
            .limit(1)
            .execute()
        )
        if not submission_res.data:
            raise HTTPException(status_code=404, detail="Selected submission was not found")
        submission = submission_res.data[0]
        if submission.get("bountyId") != bounty["id"]:
            raise HTTPException(status_code=400, detail="The selected submission does not belong to this bounty")
        if submission.get("status") != "pending":
            raise HTTPException(status_code=400, detail="Only pending submissions can be voted through the DAO")

    case = ensure_dispute_case(bounty, bounty["creator"])
    if case.get("status") in TERMINAL_CASE_STATUSES:
        raise HTTPException(status_code=400, detail="This dispute has already reached a terminal DAO outcome")

    (
        supabase.table("dispute_votes")
        .delete()
        .eq("caseId", case["id"])
        .eq("juror", current_user)
        .execute()
    )
    insert_res = supabase.table("dispute_votes").insert(
        {
            "caseId": case["id"],
            "bountyId": bounty["id"],
            "juror": current_user,
            "decision": decision,
            "submissionId": submission_id,
            "voteWeight": vote_weight,
            "reputationSnapshot": int(voter_profile.get("reputation") or 0),
            "tokenSnapshot": int(voter_profile.get("governanceTokens") or 0),
        }
    ).execute()
    if not insert_res.data:
        raise HTTPException(status_code=500, detail="Unable to record the DAO vote")

    votes = _get_case_votes(case["id"])
    tallies = _build_tallies(votes)
    quorum = int(case.get("quorum") or get_dao_quorum())

    resolution_message = "Vote recorded. Waiting for enough weighted DAO participation."
    if len(votes) >= quorum and tallies:
        top_choice = tallies[0]
        next_weight = tallies[1]["totalWeight"] if len(tallies) > 1 else -1

        if top_choice["totalWeight"] > next_weight:
            resolution = _resolve_quorum(
                case,
                bounty,
                top_choice["decision"],
                top_choice.get("submissionId"),
                resolution_weight=int(top_choice["totalWeight"]),
                votes=votes,
            )
            resolution_message = resolution.message
            case = get_dispute_case(str(bounty["id"])) or case
        else:
            resolution_message = "Vote recorded, but weighted DAO power is tied. More votes are needed."

    return {
        "message": resolution_message,
        "disputeCase": serialize_dispute_case(case, bounty, current_user=current_user),
    }
