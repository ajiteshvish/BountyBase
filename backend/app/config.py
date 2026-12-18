import os
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[1]

load_dotenv(BACKEND_DIR / ".env")


def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is required but was not set.")
    return value


def _csv_env(name: str, default: list[str]) -> list[str]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    return [item.strip() for item in raw.split(",") if item.strip()]


def _normalize_url(value: str) -> str:
    return value.strip().rstrip("/")


def _csv_url_env(name: str, default: list[str]) -> list[str]:
    return [_normalize_url(item) for item in _csv_env(name, default)]


def _pick_api_base_url(raw_value: str, *, production: bool) -> str:
    candidates = [_normalize_url(item) for item in raw_value.split(",") if item.strip()]
    if not candidates:
        return ""

    if production:
        return (
            next((value for value in candidates if value.startswith("https://")), None)
            or next(
                (
                    value
                    for value in candidates
                    if "127.0.0.1" not in value and "localhost" not in value
                ),
                None,
            )
            or candidates[0]
        )

    return candidates[0]


def _host_from_url(value: str) -> str | None:
    if not value:
        return None

    parsed = urlparse(value if "://" in value else f"https://{value}")
    return parsed.netloc or parsed.path or None


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []

    for value in values:
        cleaned = value.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)

    return result


API_ENV = os.getenv("API_ENV", "development").strip().lower()
API_HOST = os.getenv("API_HOST", "127.0.0.1").strip()
API_PORT = int(os.getenv("API_PORT", "8000"))

DEFAULT_FRONTEND_ORIGIN = (
    "https://bounty-base.vercel.app"
    if API_ENV == "production"
    else "http://localhost:3000"
)
FRONTEND_ORIGIN = _normalize_url(os.getenv("FRONTEND_ORIGIN", DEFAULT_FRONTEND_ORIGIN))

default_api_base_url = os.getenv("RENDER_EXTERNAL_URL", "").strip() or (
    "https://bountybase-fpd5.onrender.com"
    if API_ENV == "production"
    else f"http://{API_HOST}:{API_PORT}"
)
API_BASE_URL = _pick_api_base_url(
    os.getenv("API_BASE_URL", default_api_base_url),
    production=API_ENV == "production",
)

CORS_ORIGINS = _csv_url_env(
    "CORS_ORIGINS",
    _unique([FRONTEND_ORIGIN, "http://localhost:3000", "http://127.0.0.1:3000"]),
)
api_base_host = _host_from_url(API_BASE_URL)
TRUSTED_HOSTS = _csv_env(
    "TRUSTED_HOSTS",
    _unique([
        "localhost",
        "127.0.0.1",
        api_base_host or "",
    ]),
)

SUPABASE_URL = _required_env("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = (
    os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    or _required_env("SUPABASE_KEY")
)

JWT_SECRET = _required_env("JWT_SECRET")
ESCROW_ENCRYPTION_KEY = _required_env("ESCROW_ENCRYPTION_KEY")

ALGOD_SERVER = _normalize_url(
    os.getenv("ALGOD_SERVER", "https://testnet-api.4160.nodely.dev")
)
ALGOD_FALLBACK_SERVERS = _csv_url_env(
    "ALGOD_FALLBACK_SERVERS",
    [
        "https://testnet-api.4160.nodely.dev",
        "https://algorand-testnet-algod.gateway.tatum.io",
        "https://testnet-api.algonode.cloud",
    ],
)
ALGOD_TOKEN = os.getenv("ALGOD_TOKEN", "").strip()
ALGOD_PORT = os.getenv("ALGOD_PORT", "443").strip()
ALGOD_USER_AGENT = os.getenv("ALGOD_USER_AGENT", "BountyBase/1.0").strip() or "BountyBase/1.0"

NONCE_EXPIRY_SECONDS = int(os.getenv("NONCE_EXPIRY_SECONDS", "300"))
ENABLE_DOCS = os.getenv("ENABLE_DOCS", "true").strip().lower() == "true"

CONTRACT_ESCROW_ENABLED = os.getenv("CONTRACT_ESCROW_ENABLED", "false").strip().lower() == "true"
CONTRACT_DEPLOYER_MNEMONIC = os.getenv("CONTRACT_DEPLOYER_MNEMONIC", "").strip()
CONTRACT_APPROVAL_TEAL_PATH = (
    os.getenv("CONTRACT_APPROVAL_TEAL_PATH", "").strip()
    or str(BACKEND_DIR / "contract_artifacts" / "BountyEscrowContract.approval.teal")
)
CONTRACT_CLEAR_TEAL_PATH = (
    os.getenv("CONTRACT_CLEAR_TEAL_PATH", "").strip()
    or str(BACKEND_DIR / "contract_artifacts" / "BountyEscrowContract.clear.teal")
)

DAO_JUROR_ADDRESSES = _csv_env("DAO_JUROR_ADDRESSES", [])
DAO_QUORUM = max(1, int(os.getenv("DAO_QUORUM", "2")))
DAO_REVIEW_TIMEOUT_DAYS = max(1, int(os.getenv("DAO_REVIEW_TIMEOUT_DAYS", "5")))
DAO_REVIEW_TIMEOUT_MINUTES = max(0, int(os.getenv("DAO_REVIEW_TIMEOUT_MINUTES", "0")))
DAO_REVIEW_TIMEOUT_SECONDS = (
    DAO_REVIEW_TIMEOUT_MINUTES * 60 if DAO_REVIEW_TIMEOUT_MINUTES > 0 else DAO_REVIEW_TIMEOUT_DAYS * 24 * 60 * 60
)
DAO_REVIEW_TIMEOUT_LABEL = (
    f"{DAO_REVIEW_TIMEOUT_MINUTES} minute{'s' if DAO_REVIEW_TIMEOUT_MINUTES != 1 else ''}"
    if DAO_REVIEW_TIMEOUT_MINUTES > 0
    else f"{DAO_REVIEW_TIMEOUT_DAYS} day{'s' if DAO_REVIEW_TIMEOUT_DAYS != 1 else ''}"
)
DAO_INITIAL_REPUTATION = max(0, int(os.getenv("DAO_INITIAL_REPUTATION", "0")))
DAO_INITIAL_TOKENS = max(0, int(os.getenv("DAO_INITIAL_TOKENS", "0")))
DAO_MIN_REPUTATION_TO_VOTE = max(1, int(os.getenv("DAO_MIN_REPUTATION_TO_VOTE", "40")))
DAO_NEWBIE_MAX_REPUTATION = max(0, int(os.getenv("DAO_NEWBIE_MAX_REPUTATION", "39")))
DAO_INTERMEDIATE_MAX_REPUTATION = max(
    DAO_NEWBIE_MAX_REPUTATION + 1,
    int(os.getenv("DAO_INTERMEDIATE_MAX_REPUTATION", "74")),
)
DAO_EXPERT_MIN_REPUTATION = max(
    DAO_INTERMEDIATE_MAX_REPUTATION + 1,
    int(os.getenv("DAO_EXPERT_MIN_REPUTATION", "75")),
)
DAO_INTERMEDIATE_VOTE_POWER = max(1, int(os.getenv("DAO_INTERMEDIATE_VOTE_POWER", "1")))
DAO_EXPERT_VOTE_POWER = max(
    DAO_INTERMEDIATE_VOTE_POWER + 1,
    int(os.getenv("DAO_EXPERT_VOTE_POWER", "3")),
)
DAO_BOOTSTRAP_JUROR_COUNT = max(0, int(os.getenv("DAO_BOOTSTRAP_JUROR_COUNT", "5")))
DAO_BOOTSTRAP_EXPERT_COUNT = max(0, int(os.getenv("DAO_BOOTSTRAP_EXPERT_COUNT", "2")))
DAO_BOOTSTRAP_EXPERT_REPUTATION = max(
    DAO_EXPERT_MIN_REPUTATION,
    int(os.getenv("DAO_BOOTSTRAP_EXPERT_REPUTATION", "85")),
)
DAO_BOOTSTRAP_INTERMEDIATE_REPUTATION = max(
    DAO_MIN_REPUTATION_TO_VOTE,
    int(os.getenv("DAO_BOOTSTRAP_INTERMEDIATE_REPUTATION", "60")),
)
DAO_MAJORITY_REWARD_TOKENS = max(0, int(os.getenv("DAO_MAJORITY_REWARD_TOKENS", "10")))
DAO_MAJORITY_REWARD_REPUTATION = max(0, int(os.getenv("DAO_MAJORITY_REWARD_REPUTATION", "2")))
DAO_MINORITY_PENALTY_TOKENS = max(0, int(os.getenv("DAO_MINORITY_PENALTY_TOKENS", "5")))
DAO_MINORITY_PENALTY_REPUTATION = max(0, int(os.getenv("DAO_MINORITY_PENALTY_REPUTATION", "3")))
DAO_SUCCESSFUL_PROJECT_REWARD_REPUTATION = max(
    0, int(os.getenv("DAO_SUCCESSFUL_PROJECT_REWARD_REPUTATION", "5"))
)
DAO_TASK_COMPLETION_REWARD_REPUTATION = max(
    0, int(os.getenv("DAO_TASK_COMPLETION_REWARD_REPUTATION", "2"))
)
DAO_DISPUTE_WIN_REWARD_REPUTATION = max(
    0, int(os.getenv("DAO_DISPUTE_WIN_REWARD_REPUTATION", "3"))
)
DAO_DISPUTE_LOSS_PENALTY_REPUTATION = max(
    0, int(os.getenv("DAO_DISPUTE_LOSS_PENALTY_REPUTATION", "5"))
)
DAO_PARTIAL_WORK_MEDIUM_THRESHOLD = max(
    1, int(os.getenv("DAO_PARTIAL_WORK_MEDIUM_THRESHOLD", "50"))
)
DAO_PARTIAL_WORK_HIGH_THRESHOLD = max(
    DAO_PARTIAL_WORK_MEDIUM_THRESHOLD,
    int(os.getenv("DAO_PARTIAL_WORK_HIGH_THRESHOLD", "80")),
)
DAO_PARTIAL_WORK_MEDIUM_TOKENS = max(0, int(os.getenv("DAO_PARTIAL_WORK_MEDIUM_TOKENS", "4")))
DAO_PARTIAL_WORK_MEDIUM_REPUTATION = max(
    0, int(os.getenv("DAO_PARTIAL_WORK_MEDIUM_REPUTATION", "1"))
)
DAO_PARTIAL_WORK_HIGH_TOKENS = max(0, int(os.getenv("DAO_PARTIAL_WORK_HIGH_TOKENS", "8")))
DAO_PARTIAL_WORK_HIGH_REPUTATION = max(
    0, int(os.getenv("DAO_PARTIAL_WORK_HIGH_REPUTATION", "2"))
)
DAO_CREATOR_INACTIVITY_PENALTY_REPUTATION = max(
    0, int(os.getenv("DAO_CREATOR_INACTIVITY_PENALTY_REPUTATION", "4"))
)

AI_VALIDATION_ENABLED = os.getenv("AI_VALIDATION_ENABLED", "true").strip().lower() == "true"
AI_VALIDATION_PROVIDER = os.getenv("AI_VALIDATION_PROVIDER", "heuristic").strip().lower()
AI_VALIDATION_API_URL = os.getenv("AI_VALIDATION_API_URL", "https://api.openai.com/v1/chat/completions").strip()
AI_VALIDATION_API_KEY = os.getenv("AI_VALIDATION_API_KEY", "").strip()
AI_VALIDATION_MODEL = os.getenv("AI_VALIDATION_MODEL", "gpt-4o-mini").strip()
GITHUB_PAT = os.getenv("GITHUB_PAT", "").strip()
