from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from algosdk import account, mnemonic, transaction
from algosdk.atomic_transaction_composer import (
    AccountTransactionSigner,
    AtomicTransactionComposer,
    TransactionWithSigner,
)
from algosdk.abi import Method
from algosdk.encoding import decode_address, encode_address
from algosdk.logic import get_application_address
from fastapi import HTTPException

from app.algorand import algod_call_with_retry, algod_client
from app.config import (
    CONTRACT_APPROVAL_TEAL_PATH,
    CONTRACT_CLEAR_TEAL_PATH,
    CONTRACT_DEPLOYER_MNEMONIC,
    CONTRACT_ESCROW_ENABLED,
)
from app.time_utils import utc_now


BOOTSTRAP_BOUNTY_METHOD = Method.from_signature("bootstrap_bounty(address,uint64,uint64)void")
CLOSE_SUBMISSIONS_METHOD = Method.from_signature("close_submissions()void")
DAO_APPROVE_WINNER_METHOD = Method.from_signature("dao_approve_winner(address)void")
DAO_REFUND_CREATOR_METHOD = Method.from_signature("dao_refund_creator()void")
CONTRACT_APP_ACCOUNT_MIN_BALANCE_MICROALGOS = 100_000
CONTRACT_ESCROW_FEE_BUFFER_MICROALGOS = 3_000
CONTRACT_BOX_FLAT_MIN_BALANCE_MICROALGOS = 2_500
CONTRACT_BOX_BYTE_MIN_BALANCE_MICROALGOS = 400
SUBMISSION_BOX_PREFIX = b"submission:"
SUBMISSION_BOX_KEY_LENGTH = len(SUBMISSION_BOX_PREFIX) + 32
SUBMISSION_BOX_VALUE_LENGTH = 32
CONTRACT_SINGLE_SUBMISSION_BOX_MIN_BALANCE_MICROALGOS = (
    CONTRACT_BOX_FLAT_MIN_BALANCE_MICROALGOS
    + CONTRACT_BOX_BYTE_MIN_BALANCE_MICROALGOS
    * (SUBMISSION_BOX_KEY_LENGTH + SUBMISSION_BOX_VALUE_LENGTH)
)


@dataclass
class ContractDeployment:
    app_id: int
    app_address: str
    deployment_tx_id: str
    bootstrap_tx_id: str


def is_contract_escrow_enabled() -> bool:
    return CONTRACT_ESCROW_ENABLED


def required_contract_funding_microalgos(reward_microalgos: int) -> int:
    return (
        reward_microalgos
        + CONTRACT_APP_ACCOUNT_MIN_BALANCE_MICROALGOS
        + CONTRACT_SINGLE_SUBMISSION_BOX_MIN_BALANCE_MICROALGOS
        + CONTRACT_ESCROW_FEE_BUFFER_MICROALGOS
    )


def _require_deployer_signer() -> tuple[str, str, AccountTransactionSigner]:
    if not CONTRACT_DEPLOYER_MNEMONIC:
        raise HTTPException(
            status_code=500,
            detail=(
                "Contract escrow is enabled, but CONTRACT_DEPLOYER_MNEMONIC is not configured "
                "on the backend."
            ),
        )

    try:
        private_key = mnemonic.to_private_key(CONTRACT_DEPLOYER_MNEMONIC)
    except ValueError as exc:
        raise HTTPException(
            status_code=500,
            detail=(
                "CONTRACT_DEPLOYER_MNEMONIC must be a valid 25-word Algorand mnemonic "
                "on the backend."
            ),
        ) from exc

    sender = account.address_from_private_key(private_key)
    return private_key, sender, AccountTransactionSigner(private_key)


def _format_microalgos_as_algo(amount: int) -> str:
    return f"{amount / 1_000_000:.6f}".rstrip("0").rstrip(".")


def _build_deployer_balance_http_error(exc: Exception, deployer_address: str) -> HTTPException:
    detail = str(exc)
    match = re.search(r"balance\s+(\d+)\s+below min\s+(\d+)", detail)
    if not match:
        return HTTPException(status_code=500, detail=detail)

    balance = int(match.group(1))
    min_balance = int(match.group(2))
    shortfall = max(0, min_balance - balance)
    suggested_top_up = shortfall + 10_000

    return HTTPException(
        status_code=400,
        detail=(
            "The backend contract deployer wallet is underfunded for deploying a new bounty contract. "
            f"Deployer: {deployer_address}. "
            f"Current post-txn balance would be {_format_microalgos_as_algo(balance)} ALGO, "
            f"but Algorand requires at least {_format_microalgos_as_algo(min_balance)} ALGO. "
            f"Top up at least {_format_microalgos_as_algo(suggested_top_up)} ALGO to the deployer wallet "
            "and retry bounty creation."
        ),
    )


_COMPILED_PROGRAM_CACHE: dict[str, bytes] = {}


def _load_precompiled_arc56_program(path: Path) -> bytes | None:
    name = path.name.lower()
    if "approval" in name:
        program_key = "approval"
    elif "clear" in name:
        program_key = "clear"
    else:
        return None

    candidate_arc56_paths = [
        path.parent / "BountyEscrowContract.arc56.json",
        Path(__file__).resolve().parents[2]
        / "contracts"
        / "bounty_escrow"
        / "backend"
        / "contract_artifacts"
        / "BountyEscrowContract.arc56.json",
    ]
    for arc56_path in candidate_arc56_paths:
        if not arc56_path.exists():
            continue
        try:
            payload = json.loads(arc56_path.read_text())
            encoded = (payload.get("byteCode") or {}).get(program_key)
            if isinstance(encoded, str) and encoded.strip():
                return base64.b64decode(encoded)
        except Exception:
            continue
    return None


def _compile_program(path_value: str) -> bytes:
    cached = _COMPILED_PROGRAM_CACHE.get(path_value)
    if cached is not None:
        return cached

    path = Path(path_value)
    precompiled = _load_precompiled_arc56_program(path)
    if precompiled is not None:
        _COMPILED_PROGRAM_CACHE[path_value] = precompiled
        return precompiled

    if not path.exists():
        raise HTTPException(
            status_code=500,
            detail=(
                f"Missing compiled contract artifact at {path}. Compile the smart contract first "
                "and point CONTRACT_APPROVAL_TEAL_PATH / CONTRACT_CLEAR_TEAL_PATH to the generated TEAL files."
            ),
        )

    source = path.read_text()
    compiled = algod_call_with_retry(
        "compiling the smart contract",
        lambda: algod_client.compile(source),
    )
    compiled_bytes = base64.b64decode(compiled["result"])
    _COMPILED_PROGRAM_CACHE[path_value] = compiled_bytes
    return compiled_bytes


def _load_contract_global_state(app_id: int) -> dict:
    app_info = algod_call_with_retry(
        "loading the bounty contract state",
        lambda: algod_client.application_info(app_id),
    )
    entries = ((app_info.get("params") or {}).get("global-state")) or []

    decoded_state: dict[str, object] = {}
    for entry in entries:
        key_raw = base64.b64decode(entry["key"])
        key = key_raw.decode("utf-8")
        value = entry.get("value") or {}
        value_type = value.get("type")

        if value_type == 1:
            raw_bytes = base64.b64decode(value.get("bytes") or "")
            if key in {"creator", "winner"}:
                decoded_state[key] = encode_address(raw_bytes) if raw_bytes and any(raw_bytes) else None
            elif key == "status":
                decoded_state[key] = raw_bytes.decode("utf-8")
            else:
                decoded_state[key] = raw_bytes
        else:
            decoded_state[key] = value.get("uint", 0)

    return decoded_state


def get_contract_state(app_id: int) -> dict[str, object]:
    state = _load_contract_global_state(app_id)
    if not state:
        raise HTTPException(status_code=500, detail=f"Contract state for app {app_id} could not be loaded")
    return state


def get_contract_submission_hash(app_id: int, submitter: str) -> bytes | None:
    box_name = b"submission:" + decode_address(submitter)
    try:
        payload = algod_call_with_retry(
            "loading the submission box from the bounty contract",
            lambda: algod_client.application_box_by_name(app_id, box_name),
        )
    except Exception:
        return None

    if isinstance(payload, bytes):
        return payload

    raw_value = payload.get("value") if isinstance(payload, dict) else None
    if isinstance(raw_value, str):
        try:
            return base64.b64decode(raw_value)
        except Exception:
            return None
    if isinstance(raw_value, bytes):
        return raw_value
    return None


def _get_contract_submission_box_reference(submitter: str) -> tuple[int, bytes]:
    return (0, SUBMISSION_BOX_PREFIX + decode_address(submitter))


def _get_contract_account_snapshot(app_id: int) -> dict[str, int | str]:
    app_address = get_application_address(app_id)
    account_info = algod_call_with_retry(
        "loading the bounty contract account balance",
        lambda: algod_client.account_info(app_address),
    )
    return {
        "appAddress": app_address,
        "amount": int(account_info.get("amount", 0)),
        "minBalance": int(account_info.get("min-balance", 0)),
    }


def _get_contract_settlement_top_up_amount(
    *,
    app_amount: int,
    app_min_balance: int,
    reward_microalgos: int,
) -> int:
    return max(0, reward_microalgos + app_min_balance - app_amount)


def execute_contract_dispute_settlement(
    *,
    app_id: int,
    creator_address: str,
    reward_microalgos: int,
    winner_address: str | None = None,
) -> str:
    _, sender, signer = _require_deployer_signer()

    contract_snapshot = _get_contract_account_snapshot(app_id)
    top_up_amount = _get_contract_settlement_top_up_amount(
        app_amount=int(contract_snapshot["amount"]),
        app_min_balance=int(contract_snapshot["minBalance"]),
        reward_microalgos=reward_microalgos,
    )

    payment_params = algod_call_with_retry(
        "fetching transaction params for DAO settlement funding",
        algod_client.suggested_params,
    )
    payment_params.flat_fee = True
    payment_params.fee = 1_000

    app_call_params = algod_call_with_retry(
        "fetching transaction params for DAO settlement app call",
        algod_client.suggested_params,
    )
    app_call_params.flat_fee = True
    app_call_params.fee = 3_000

    atc = AtomicTransactionComposer()
    if top_up_amount > 0:
        atc.add_transaction(
            TransactionWithSigner(
                txn=transaction.PaymentTxn(
                    sender=sender,
                    sp=payment_params,
                    receiver=str(contract_snapshot["appAddress"]),
                    amt=top_up_amount,
                ),
                signer=signer,
            )
        )

    if winner_address:
        atc.add_method_call(
            app_id=app_id,
            method=DAO_APPROVE_WINNER_METHOD,
            sender=sender,
            sp=app_call_params,
            signer=signer,
            method_args=[winner_address],
            accounts=[winner_address, creator_address],
            boxes=[_get_contract_submission_box_reference(winner_address)],
        )
    else:
        atc.add_method_call(
            app_id=app_id,
            method=DAO_REFUND_CREATOR_METHOD,
            sender=sender,
            sp=app_call_params,
            signer=signer,
            method_args=[],
            accounts=[creator_address],
        )

    try:
        result = algod_call_with_retry(
            "executing the DAO settlement contract call",
            lambda: atc.execute(algod_client, 8),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=(
                "Unable to execute the on-chain DAO settlement. "
                "If this contract bounty was deployed before April 4, 2026, it predates the "
                "DAO settlement upgrade and must be recreated with the new contract version. "
                f"Underlying error: {exc}"
            ),
        ) from exc
    app_call_tx_id = result.tx_ids[-1]
    settlement_txn = algod_call_with_retry(
        "loading the DAO settlement transaction details",
        lambda: algod_client.pending_transaction_info(app_call_tx_id),
    )
    inner_txns = settlement_txn.get("inner-txns") or []
    if inner_txns:
        return inner_txns[0].get("txid") or app_call_tx_id
    return app_call_tx_id


def close_contract_submissions(app_id: int) -> str:
    private_key, sender, signer = _require_deployer_signer()
    params = algod_call_with_retry(
        "fetching transaction params for close_submissions",
        algod_client.suggested_params,
    )

    atc = AtomicTransactionComposer()
    atc.add_method_call(
        app_id=app_id,
        method=CLOSE_SUBMISSIONS_METHOD,
        sender=sender,
        sp=params,
        signer=signer,
        method_args=[],
    )
    result = algod_call_with_retry(
        "executing the close_submissions contract call",
        lambda: atc.execute(algod_client, 8),
    )
    return result.tx_ids[0]


def sync_contract_bounty_state(bounty: dict) -> dict:
    app_id = bounty.get("contractAppId")
    if not app_id:
        return bounty

    state = get_contract_state(int(app_id))
    current_status = state.get("status")
    deadline_unix = state.get("deadline")

    if (
        current_status == "open"
        and isinstance(deadline_unix, int)
        and deadline_unix <= int(utc_now().timestamp())
    ):
        close_contract_submissions(int(app_id))
        state = get_contract_state(int(app_id))
        current_status = state.get("status")

    next_bounty = dict(bounty)
    if isinstance(current_status, str):
        next_bounty["status"] = current_status
    review_started_unix = state.get("review_started_at")
    if isinstance(review_started_unix, int) and review_started_unix > 0:
        next_bounty["reviewStartedAt"] = datetime.fromtimestamp(
            review_started_unix, tz=timezone.utc
        ).isoformat()
    if current_status == "completed" and state.get("winner"):
        next_bounty["winner"] = state["winner"]
    return next_bounty


def deploy_and_bootstrap_bounty_contract(
    creator_address: str,
    reward_microalgos: int,
    deadline_unix: int,
) -> ContractDeployment:
    private_key, deployer_address, signer = _require_deployer_signer()

    approval_program = _compile_program(CONTRACT_APPROVAL_TEAL_PATH)
    clear_program = _compile_program(CONTRACT_CLEAR_TEAL_PATH)

    params = algod_call_with_retry(
        "fetching transaction params for contract deployment",
        algod_client.suggested_params,
    )
    app_create_txn = transaction.ApplicationCreateTxn(
        sender=deployer_address,
        sp=params,
        on_complete=transaction.OnComplete.NoOpOC,
        approval_program=approval_program,
        clear_program=clear_program,
        global_schema=transaction.StateSchema(num_uints=4, num_byte_slices=3),
        local_schema=transaction.StateSchema(num_uints=0, num_byte_slices=0),
        extra_pages=2,
    )

    signed_create = app_create_txn.sign(private_key)
    try:
        deployment_tx_id = algod_call_with_retry(
            "sending the contract deployment transaction",
            lambda: algod_client.send_transaction(signed_create),
        )
    except Exception as exc:
        raise _build_deployer_balance_http_error(exc, deployer_address) from exc
    confirmation = algod_call_with_retry(
        "waiting for the contract deployment confirmation",
        lambda: transaction.wait_for_confirmation(algod_client, deployment_tx_id, 8),
    )
    app_id = confirmation["application-index"]

    params = algod_call_with_retry(
        "fetching transaction params for contract bootstrap",
        algod_client.suggested_params,
    )
    atc = AtomicTransactionComposer()
    atc.add_method_call(
        app_id=app_id,
        method=BOOTSTRAP_BOUNTY_METHOD,
        sender=deployer_address,
        sp=params,
        signer=signer,
        method_args=[creator_address, reward_microalgos, deadline_unix],
    )
    try:
        result = algod_call_with_retry(
            "executing the contract bootstrap call",
            lambda: atc.execute(algod_client, 8),
        )
    except Exception as exc:
        raise _build_deployer_balance_http_error(exc, deployer_address) from exc
    bootstrap_tx_id = result.tx_ids[0]

    return ContractDeployment(
        app_id=app_id,
        app_address=get_application_address(app_id),
        deployment_tx_id=deployment_tx_id,
        bootstrap_tx_id=bootstrap_tx_id,
    )
