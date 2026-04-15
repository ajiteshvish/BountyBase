from datetime import timedelta

from app.config import DAO_REVIEW_TIMEOUT_LABEL, DAO_REVIEW_TIMEOUT_SECONDS
from app.contract_escrow import sync_contract_bounty_state
from app.dao_governance import ensure_dispute_case
from app.db import supabase
from app.time_utils import parse_deadline, utc_now


ACTIVE_BOUNTY_STATUSES = {"open"}
REVIEWABLE_BOUNTY_STATUSES = {"open", "under_review"}
TERMINAL_BOUNTY_STATUSES = {"completed", "disputed", "expired", "refunded"}


def _attach_review_window_metadata(bounty: dict) -> dict:
    next_bounty = dict(bounty)
    next_bounty["reviewTimeoutSeconds"] = DAO_REVIEW_TIMEOUT_SECONDS
    next_bounty["reviewTimeoutLabel"] = DAO_REVIEW_TIMEOUT_LABEL

    review_started_at = bounty.get("reviewStartedAt")
    if not review_started_at:
        next_bounty["nextAutoDisputeAt"] = None
        return next_bounty

    try:
        review_started_dt = parse_deadline(review_started_at)
    except ValueError:
        next_bounty["nextAutoDisputeAt"] = None
        return next_bounty

    next_bounty["nextAutoDisputeAt"] = (
        review_started_dt + timedelta(seconds=DAO_REVIEW_TIMEOUT_SECONDS)
    ).isoformat()
    return next_bounty


def _persist_bounty_state(bounty_id: str, update_fields: dict) -> None:
    try:
        supabase.table("bounties").update(update_fields).eq("id", bounty_id).execute()
    except Exception as exc:
        print(f"Bounty state persistence warning for {bounty_id}: {exc}")


def count_bounty_submissions(bounty_id: str) -> int:
    response = (
        supabase.table("submissions")
        .select("id")
        .eq("bountyId", bounty_id)
        .execute()
    )
    return len(response.data or [])


def _maybe_auto_dispute_bounty(bounty: dict) -> dict:
    if bounty.get("status") != "under_review":
        return bounty

    bounty_id = bounty.get("id")
    review_started_at = bounty.get("reviewStartedAt")
    if not bounty_id or not review_started_at:
        return bounty

    try:
        review_started_dt = parse_deadline(review_started_at)
    except ValueError:
        return bounty

    if review_started_dt + timedelta(seconds=DAO_REVIEW_TIMEOUT_SECONDS) > utc_now():
        return _attach_review_window_metadata(bounty)

    auto_disputed_at = utc_now().isoformat()
    next_bounty = dict(bounty)
    next_bounty["status"] = "disputed"
    next_bounty["autoDisputedAt"] = auto_disputed_at
    _persist_bounty_state(
        bounty_id,
        {
            "status": "disputed",
            "autoDisputedAt": auto_disputed_at,
        },
    )
    ensure_dispute_case(
        next_bounty,
        bounty["creator"],
        auto_triggered=True,
        auto_triggered_at=auto_disputed_at,
    )
    return _attach_review_window_metadata(next_bounty)


def sync_bounty_state(bounty: dict) -> dict:
    bounty_id = bounty.get("id")

    if bounty.get("escrowMode") == "contract":
        try:
            synced_bounty = sync_contract_bounty_state(bounty)
        except Exception:
            return bounty

        update_fields: dict[str, object] = {}
        for key in ("status", "winner", "reviewStartedAt"):
            if synced_bounty.get(key) != bounty.get(key) and synced_bounty.get(key) is not None:
                update_fields[key] = synced_bounty.get(key)
        if update_fields and bounty_id:
            _persist_bounty_state(bounty_id, update_fields)

        return _attach_review_window_metadata(_maybe_auto_dispute_bounty(synced_bounty))

    status = bounty.get("status")
    deadline = bounty.get("deadline")

    if status == "open" and bounty_id and deadline:
        try:
            deadline_dt = parse_deadline(deadline)
        except ValueError:
            return bounty

        if deadline_dt < utc_now():
            next_status = "under_review" if count_bounty_submissions(bounty_id) else "expired"
            if next_status != status:
                update_fields = {"status": next_status}
                next_bounty = dict(bounty)
                next_bounty["status"] = next_status
                if next_status == "under_review":
                    review_started_at = bounty.get("reviewStartedAt") or utc_now().isoformat()
                    update_fields["reviewStartedAt"] = review_started_at
                    next_bounty["reviewStartedAt"] = review_started_at
                _persist_bounty_state(bounty_id, update_fields)
                bounty = next_bounty

    return _attach_review_window_metadata(_maybe_auto_dispute_bounty(bounty))
