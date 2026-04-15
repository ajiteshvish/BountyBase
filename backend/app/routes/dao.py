from fastapi import APIRouter, Depends, HTTPException

from app.auth import get_current_user, get_optional_current_user
from app.bounty_status import sync_bounty_state
from app.dao_governance import (
    cast_juror_vote,
    get_dao_leaderboard,
    get_governance_bounty_feed,
    get_dispute_case,
    promote_demo_voter,
    seed_demo_dao_profiles,
    serialize_dispute_case,
    sync_demo_bounty_states,
)
from app.db import supabase
from app.schemas import DaoVoteCreate

router = APIRouter()


@router.get("/leaderboard")
def get_leaderboard(
    limit: int = 25,
    current_user: str | None = Depends(get_optional_current_user),
):
    return {
        "success": True,
        "data": get_dao_leaderboard(limit=limit, current_user=current_user),
    }


@router.post("/demo/bootstrap")
def bootstrap_demo_dao(current_user: str = Depends(get_current_user)):
    seeded_profiles = seed_demo_dao_profiles(reset_existing=True)
    synced_bounties = sync_demo_bounty_states()
    return {
        "success": True,
        "message": "Demo DAO profiles were seeded in Supabase and recent bounty states were synced.",
        "data": {
            "seededProfiles": seeded_profiles,
            "syncedBounties": synced_bounties,
            "leaderboard": get_dao_leaderboard(current_user=current_user),
        },
    }


@router.post("/demo/promote-self")
def promote_current_wallet_for_demo(
    tier: str = "expert",
    current_user: str = Depends(get_current_user),
):
    profile = promote_demo_voter(current_user, tier=tier)
    return {
        "success": True,
        "message": f"Connected wallet is now ready for DAO demo voting as {profile['reputationLevel']}.",
        "data": {
            "profile": profile,
            "leaderboard": get_dao_leaderboard(current_user=current_user),
        },
    }


@router.get("/bounties")
def get_governance_bounties(
    status: str = "all",
    limit: int = 50,
    current_user: str | None = Depends(get_optional_current_user),
):
    return {
        "success": True,
        "data": {
            "items": get_governance_bounty_feed(status=status, limit=limit),
            "status": status,
            "currentUserProfile": get_dao_leaderboard(limit=1, current_user=current_user).get("currentUserProfile"),
        },
    }


@router.get("/status")
def get_dispute_status(
    bountyId: str,
    current_user: str | None = Depends(get_optional_current_user),
):
    bounty_res = supabase.table("bounties").select("*").eq("id", bountyId).limit(1).execute()
    if not bounty_res.data:
        raise HTTPException(status_code=404, detail="Bounty not found")

    bounty = sync_bounty_state(bounty_res.data[0])
    case = get_dispute_case(bountyId)
    if not case:
        return {
            "success": True,
            "data": None,
        }

    return {
        "success": True,
        "data": serialize_dispute_case(case, bounty, current_user=current_user),
    }


@router.post("/vote")
def vote_on_dispute(payload: DaoVoteCreate, current_user: str = Depends(get_current_user)):
    bounty_res = supabase.table("bounties").select("*").eq("id", payload.bountyId).limit(1).execute()
    if not bounty_res.data:
        raise HTTPException(status_code=404, detail="Bounty not found")

    bounty = sync_bounty_state(bounty_res.data[0])
    result = cast_juror_vote(
        bounty=bounty,
        current_user=current_user,
        decision=payload.decision,
        submission_id=payload.submissionId,
    )
    return {
        "success": True,
        **result,
    }
