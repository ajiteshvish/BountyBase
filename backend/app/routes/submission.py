import base64
import hashlib
from typing import Optional

from algosdk.abi import ABIType, Method
from fastapi import APIRouter, Depends, HTTPException

from app.ai_validation import (
    create_or_update_submission_ai_review,
    generate_submission_review_payload,
    get_ai_reviews_by_submission_ids,
    refresh_submission_ai_review,
)
from app.algorand import algod_call_with_retry, algod_client
from app.auth import get_current_user, get_optional_current_user
from app.bounty_status import sync_bounty_state
from app.contract_escrow import get_contract_submission_hash
from app.dao_governance import is_juror
from app.db import supabase
from app.schemas import (
    SubmissionCreate,
    SubmissionDraftUpsert,
    SubmissionReviewRefresh,
)
from app.time_utils import parse_deadline, utc_now

router = APIRouter()
SUBMIT_WORK_SELECTOR = Method.from_signature("submit_work(byte[])void").get_selector()


def bounty_submission_proof_hash(description: str, proof_link: str) -> bytes:
    payload = f"description:{description.strip()}\nproofLink:{proof_link.strip()}".encode("utf-8")
    return hashlib.sha256(payload).digest()


def decode_arc4_dynamic_bytes_arg(arg: bytes) -> bytes:
    try:
        decoded = ABIType.from_string("byte[]").decode(arg)
        return bytes(decoded)
    except Exception:
        return arg


def _normalize_submission_input(description: str, proof_link: str) -> tuple[str, str]:
    normalized_description = description.strip()
    normalized_proof_link = proof_link.strip()

    if len(normalized_description) < 10:
        raise HTTPException(status_code=400, detail="Description must be at least 10 characters long")
    if len(normalized_proof_link) < 8:
        raise HTTPException(status_code=400, detail="Proof link must be at least 8 characters long")

    return normalized_description, normalized_proof_link


def _load_submission_ready_bounty(bounty_id: str, submitter: str) -> dict:
    res = (
        supabase.table("bounties")
        .select("id, title, description, reward, deadline, creator, status, escrowMode, contractAppId")
        .eq("id", bounty_id)
        .limit(1)
        .execute()
    )
    if not res.data:
        raise HTTPException(status_code=400, detail="Bounty is not active or does not exist")

    bounty = sync_bounty_state(res.data[0])
    if bounty.get("status") != "open":
        raise HTTPException(status_code=400, detail="Bounty is not active or does not exist")

    deadline = bounty.get("deadline")
    try:
        deadline_dt = parse_deadline(deadline) if deadline else None
    except ValueError as exc:
        raise HTTPException(status_code=500, detail="Stored bounty deadline is invalid") from exc

    if deadline_dt and deadline_dt < utc_now():
        raise HTTPException(status_code=400, detail="Bounty deadline has already passed")

    if bounty.get("creator") == submitter:
        raise HTTPException(status_code=400, detail="Bounty creators cannot submit to their own bounty")

    return bounty


def _get_existing_final_submission(bounty_id: str, submitter: str) -> dict | None:
    response = (
        supabase.table("submissions")
        .select("*")
        .eq("bountyId", bounty_id)
        .eq("submitter", submitter)
        .limit(1)
        .execute()
    )
    if not response.data:
        return None
    return response.data[0]


def _get_submission_draft(bounty_id: str, submitter: str) -> dict | None:
    try:
        response = (
            supabase.table("submission_drafts")
            .select("*")
            .eq("bountyId", bounty_id)
            .eq("submitter", submitter)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        _raise_submission_drafts_migration_error(exc)
    if not response.data:
        return None
    return response.data[0]


def _delete_submission_draft(bounty_id: str, submitter: str) -> None:
    try:
        (
            supabase.table("submission_drafts")
            .delete()
            .eq("bountyId", bounty_id)
            .eq("submitter", submitter)
            .execute()
        )
    except Exception:
        return


def _serialize_submission_draft(draft: dict | None) -> dict | None:
    if not draft:
        return None

    return {
        "id": draft.get("id"),
        "bountyId": draft.get("bountyId"),
        "submitter": draft.get("submitter"),
        "description": draft.get("description"),
        "proofLink": draft.get("proofLink"),
        "status": draft.get("status") or "draft",
        "submittedAt": draft.get("updatedAt") or draft.get("createdAt"),
        "updatedAt": draft.get("updatedAt"),
        "aiReview": draft.get("aiReview"),
    }


def _raise_submission_drafts_migration_error(exc: Exception) -> None:
    message = str(exc)
    if "submission_drafts" in message.lower():
        raise HTTPException(
            status_code=500,
            detail=(
                "Submission drafts require the Supabase migration "
                "`supabase/migrations/20260404_submission_drafts.sql`."
            ),
        ) from exc
    raise exc


def _verify_contract_submission(
    *,
    bounty: dict,
    submitter: str,
    description: str,
    proof_link: str,
    tx_id: str | None,
) -> None:
    contract_app_id = bounty.get("contractAppId")
    if not contract_app_id:
        raise HTTPException(status_code=500, detail="Contract-backed bounty is missing its contractAppId")

    expected_hash = bounty_submission_proof_hash(description, proof_link)

    if not tx_id:
        on_chain_hash = get_contract_submission_hash(int(contract_app_id), submitter)
        if on_chain_hash and on_chain_hash != expected_hash:
            raise HTTPException(
                status_code=400,
                detail=(
                    "This wallet already has an on-chain submission for the bounty, "
                    "but the stored submission hash does not match the description and proof link you just entered. "
                    "Reuse the exact same description and proof link from the original submission, or use a fresh freelancer wallet."
                ),
            )
        if on_chain_hash != expected_hash:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Contract-backed submissions must include the Algorand app-call transaction ID, "
                    "or an existing on-chain submission with the same description and proof link."
                ),
            )
        return

    txn = algod_call_with_retry(
        "loading contract submission transaction details",
        lambda: algod_client.pending_transaction_info(tx_id),
    )
    if not txn:
        raise HTTPException(status_code=404, detail="Submission transaction was not found on Algorand")
    if txn.get("pool-error"):
        raise HTTPException(status_code=400, detail=f"Submission transaction was rejected: {txn['pool-error']}")
    if not txn.get("confirmed-round"):
        raise HTTPException(status_code=400, detail="Submission transaction is not confirmed yet")

    txn_payload = ((txn.get("txn") or {}).get("txn")) or {}
    application_txn = txn.get("application-transaction") or {}
    tx_type = txn.get("tx-type") or txn_payload.get("type")
    sender = txn.get("sender") or txn_payload.get("snd")
    app_id = application_txn.get("application-id") or txn_payload.get("apid")
    app_args = [
        base64.b64decode(arg) if isinstance(arg, str) else bytes(arg)
        for arg in (application_txn.get("application-args") or txn_payload.get("apaa") or [])
    ]

    if tx_type != "appl":
        raise HTTPException(status_code=400, detail="Submission transaction must be an application call")
    if sender != submitter:
        raise HTTPException(status_code=400, detail="Submission transaction sender does not match the authenticated wallet")
    if int(app_id or 0) != int(contract_app_id):
        raise HTTPException(status_code=400, detail="Submission transaction does not target this bounty contract")
    if not app_args or app_args[0] != SUBMIT_WORK_SELECTOR:
        raise HTTPException(status_code=400, detail="Submission transaction did not call submit_work")
    submitted_hash = decode_arc4_dynamic_bytes_arg(app_args[1]) if len(app_args) >= 2 else b""
    if len(app_args) < 2 or submitted_hash != expected_hash:
        raise HTTPException(status_code=400, detail="Submission proof hash does not match the provided description and proof link")


def _upsert_submission_draft(
    *,
    bounty: dict,
    submitter: str,
    description: str,
    proof_link: str,
) -> dict:
    ai_review = generate_submission_review_payload(
        bounty,
        {
            "id": None,
            "bountyId": bounty["id"],
            "submitter": submitter,
            "description": description,
            "proofLink": proof_link,
        },
        draft_mode=True,
    )
    draft_row = {
        "bountyId": bounty["id"],
        "submitter": submitter,
        "description": description,
        "proofLink": proof_link,
        "status": "draft",
        "aiReview": ai_review,
    }
    try:
        response = (
            supabase.table("submission_drafts")
            .upsert(draft_row, on_conflict="bountyId,submitter")
            .execute()
        )
    except Exception as exc:
        _raise_submission_drafts_migration_error(exc)
    if response.data:
        return response.data[0]

    fallback = _get_submission_draft(str(bounty["id"]), submitter)
    if fallback:
        return fallback
    raise HTTPException(status_code=500, detail="Unable to save the submission draft")


@router.get("/draft")
def get_submission_draft(
    bountyId: str,
    current_user: str = Depends(get_current_user),
):
    try:
        draft = _get_submission_draft(bountyId, current_user)
        return {"success": True, "data": _serialize_submission_draft(draft)}
    except HTTPException:
        raise
    except Exception as exc:
        print(f"Submission draft fetch error: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/draft")
def save_submission_draft(
    payload: SubmissionDraftUpsert,
    current_user: str = Depends(get_current_user),
):
    try:
        submitter = current_user
        description, proof_link = _normalize_submission_input(payload.description, payload.proofLink)
        bounty = _load_submission_ready_bounty(payload.bountyId, submitter)

        existing_final = _get_existing_final_submission(payload.bountyId, submitter)
        if existing_final:
            raise HTTPException(status_code=400, detail="You have already finalized a submission for this bounty.")

        draft = _upsert_submission_draft(
            bounty=bounty,
            submitter=submitter,
            description=description,
            proof_link=proof_link,
        )
        return {
            "success": True,
            "draftId": draft["id"],
            "draft": _serialize_submission_draft(draft),
            "aiReview": draft.get("aiReview"),
            "message": "Draft saved. AI review refreshed for your latest version.",
        }
    except HTTPException:
        raise
    except Exception as exc:
        print(f"Submission draft save error: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/submit")
def submit_work(payload: SubmissionCreate, current_user: str = Depends(get_current_user)):
    try:
        bounty_id = payload.bountyId
        submitter = current_user
        description, proof_link = _normalize_submission_input(payload.description, payload.proofLink)
        tx_id = payload.txId

        bounty = _load_submission_ready_bounty(bounty_id, submitter)

        existing = _get_existing_final_submission(bounty_id, submitter)
        if existing:
            raise HTTPException(status_code=400, detail="You have already submitted work for this bounty.")

        if bounty.get("escrowMode") == "contract":
            _verify_contract_submission(
                bounty=bounty,
                submitter=submitter,
                description=description,
                proof_link=proof_link,
                tx_id=tx_id,
            )

        res = (
            supabase.table("submissions")
            .insert(
                {
                    "bountyId": bounty_id,
                    "submitter": submitter,
                    "description": description,
                    "proofLink": proof_link,
                    "status": "pending",
                }
            )
            .execute()
        )
        if not res.data:
            raise HTTPException(status_code=500, detail="Failed to insert submission")

        submission_row = res.data[0]
        ai_review = create_or_update_submission_ai_review(bounty, submission_row)
        _delete_submission_draft(bounty_id, submitter)

        return {
            "success": True,
            "submissionId": submission_row["id"],
            "aiReview": ai_review,
            "message": "Final submission sent successfully. The client can now review it.",
        }
    except HTTPException:
        raise
    except Exception as exc:
        print(f"Submission error: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/get", response_model=dict)
def get_submissions(
    bountyId: Optional[str] = None,
    submitter: Optional[str] = None,
    current_user: str | None = Depends(get_optional_current_user),
):
    try:
        query = supabase.table("submissions").select("*")

        if bountyId:
            query = query.eq("bountyId", bountyId)
        elif submitter:
            if current_user != submitter:
                raise HTTPException(
                    status_code=403,
                    detail="Submission history is private. Authenticate as the submitter to view it.",
                )
            query = query.eq("submitter", submitter)
        else:
            raise HTTPException(status_code=400, detail="Provide bountyId or submitter")

        res = query.order("submittedAt", desc=True).execute()
        submissions = res.data or []
        ai_reviews = get_ai_reviews_by_submission_ids([submission["id"] for submission in submissions])
        bounties_by_id: dict[str, dict] = {}

        for submission in submissions:
            if submission["id"] in ai_reviews:
                continue
            bounty_id = submission.get("bountyId")
            if not bounty_id:
                continue
            if bounty_id not in bounties_by_id:
                bounty_res = (
                    supabase.table("bounties")
                    .select("id, title, description, reward, deadline, creator, escrowMode, contractAppId")
                    .eq("id", bounty_id)
                    .limit(1)
                    .execute()
                )
                bounties_by_id[bounty_id] = bounty_res.data[0] if bounty_res.data else {}
            bounty = bounties_by_id[bounty_id]
            if bounty:
                ai_reviews[submission["id"]] = create_or_update_submission_ai_review(bounty, submission)

        for submission in submissions:
            submission["aiReview"] = ai_reviews.get(submission["id"])
        return {"success": True, "data": submissions}
    except HTTPException:
        raise
    except Exception as exc:
        print(f"Submission fetch error: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/review")
def rerun_submission_ai_review(
    payload: SubmissionReviewRefresh,
    current_user: str = Depends(get_current_user),
):
    try:
        submission_res = (
            supabase.table("submissions")
            .select("*")
            .eq("id", payload.submissionId)
            .limit(1)
            .execute()
        )
        if not submission_res.data:
            raise HTTPException(status_code=404, detail="Submission not found")

        submission = submission_res.data[0]
        bounty_res = (
            supabase.table("bounties")
            .select("id, creator, status")
            .eq("id", submission["bountyId"])
            .limit(1)
            .execute()
        )
        if not bounty_res.data:
            raise HTTPException(status_code=404, detail="Bounty not found")

        bounty = bounty_res.data[0]
        if current_user not in {submission["submitter"], bounty["creator"]} and not is_juror(current_user):
            raise HTTPException(
                status_code=403,
                detail="Only the submitter, bounty creator, or a configured DAO juror can rerun AI validation",
            )

        ai_review = refresh_submission_ai_review(payload.submissionId)
        return {"success": True, "aiReview": ai_review}
    except HTTPException:
        raise
    except Exception as exc:
        print(f"Submission AI review error: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))
