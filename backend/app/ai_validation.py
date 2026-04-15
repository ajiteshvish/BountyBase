from __future__ import annotations

import json
import re
import ssl
from ast import literal_eval
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import unescape
from typing import Any
from urllib import error, parse, request

import certifi
from fastapi import HTTPException

from app.config import (
    AI_VALIDATION_API_KEY,
    AI_VALIDATION_API_URL,
    AI_VALIDATION_ENABLED,
    AI_VALIDATION_MODEL,
    AI_VALIDATION_PROVIDER,
    GITHUB_PAT,
)
from app.db import supabase

RECOMMENDED = "recommended"
NEEDS_REVIEW = "needs_review"
HIGH_RISK = "high_risk"
HTTPS_CONTEXT = ssl.create_default_context(cafile=certifi.where())
BountyComplexity = str


@dataclass
class ValidationReview:
    provider: str
    status: str
    review_mode: str
    recommendation: str | None
    summary: str
    confidence: int
    relevance_score: int
    completeness_score: int
    risk_score: int
    flags: list[str]
    evidence_preview: str | None = None
    code_signals: dict[str, Any] | None = None
    raw_response: dict[str, Any] | None = None

    def to_payload(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "status": self.status,
            "reviewMode": self.review_mode,
            "recommendation": self.recommendation,
            "summary": self.summary,
            "confidence": self.confidence,
            "relevanceScore": self.relevance_score,
            "completenessScore": self.completeness_score,
            "riskScore": self.risk_score,
            "flags": self.flags,
            "evidencePreview": self.evidence_preview,
            "codeSignals": self.code_signals,
            "rawResponse": self.raw_response,
        }


@dataclass
class BountyBlueprint:
    title: str
    description: str
    deliverables: str
    acceptance_criteria: str
    required_skills: list[str]
    complexity: BountyComplexity
    estimated_duration_days: int
    reward_suggestion: float
    deadline_suggestion: str
    provider: str
    summary: str

    def to_payload(self) -> dict[str, Any]:
        return {
            "schemaVersion": "2026-04-05",
            "title": self.title,
            "description": self.description,
            "deliverables": self.deliverables,
            "acceptanceCriteria": self.acceptance_criteria,
            "requiredSkills": self.required_skills,
            "complexity": self.complexity,
            "estimatedDurationDays": self.estimated_duration_days,
            "rewardSuggestion": self.reward_suggestion,
            "deadlineSuggestion": self.deadline_suggestion,
            "provider": self.provider,
            "summary": self.summary,
        }

    def to_row(self, submission_id: str, bounty_id: str) -> dict[str, Any]:
        return {
            "submissionId": submission_id,
            "bountyId": bounty_id,
            **self.to_payload(),
        }


def _retry_ai_review_upsert_without_missing_columns(review_row: dict[str, Any], error_message: str):
    fallback_row = dict(review_row)
    lowered = error_message.lower()

    missing_columns = []
    for column in ("codeSignals", "reviewMode", "evidencePreview", "rawResponse"):
        if column.lower() in lowered:
            missing_columns.append(column)

    if not missing_columns:
        raise RuntimeError(error_message)

    for column in missing_columns:
        fallback_row.pop(column, None)

    response = (
        supabase.table("ai_reviews")
        .upsert(fallback_row, on_conflict="submissionId")
        .execute()
    )
    result = (response.data or [fallback_row])[0]

    for column in missing_columns:
        result.setdefault(column, None)
    return result


def _clamp_score(value: int) -> int:
    return max(0, min(100, value))


def _tokenize(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]{3,}", text.lower())
        if token not in {"the", "and", "for", "with", "that", "this", "your", "from", "have"}
    }


def _normalize_skill_list(skills: list[str]) -> list[str]:
    seen: set[str] = set()
    normalized: list[str] = []
    for skill in skills:
        cleaned = re.sub(r"\s+", " ", skill).strip(" ,.-")
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(cleaned)
    return normalized[:8]


def _clamp_duration_days(value: int) -> int:
    return max(1, min(90, value))


def _clamp_reward_suggestion(value: float) -> float:
    return max(1.0, min(5000.0, round(value, 2)))


def _normalize_checklist_items(value: Any) -> list[str]:
    if value is None:
        return []

    if isinstance(value, (list, tuple)):
        raw_items = [str(item).strip() for item in value]
    else:
        text = str(value).strip()
        if not text:
            return []

        parsed_list: list[str] | None = None
        if text.startswith("[") and text.endswith("]"):
            for parser in (json.loads, literal_eval):
                try:
                    parsed = parser(text)
                except Exception:
                    continue
                if isinstance(parsed, (list, tuple)):
                    parsed_list = [str(item).strip() for item in parsed]
                    break

        if parsed_list is not None:
            raw_items = parsed_list
        elif "\n" in text:
            raw_items = [line.strip() for line in text.splitlines()]
        else:
            raw_items = re.split(r"\s*(?:\d+\.\s+|[-*]\s+)\s*", text)

    normalized: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        cleaned = re.sub(r"^\s*(?:[-*]\s+|\d+\.\s+)", "", item).strip(" \t\r\n'\"")
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.;")
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(cleaned)
    return normalized[:8]


def _checklist_text(value: Any, fallback: list[str] | None = None) -> str:
    items = _normalize_checklist_items(value)
    if not items and fallback:
        items = fallback
    return "\n".join(f"- {item}" for item in items if item)


def _normalize_deadline_suggestion(value: str | None, fallback_days: int) -> str:
    fallback = (datetime.utcnow() + timedelta(days=fallback_days + 3)).replace(
        hour=18,
        minute=0,
        second=0,
        microsecond=0,
    )

    if not value:
        return fallback.strftime("%Y-%m-%dT%H:%M")

    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"

    try:
        parsed = datetime.fromisoformat(normalized)
        if "T" not in normalized:
            candidate = datetime.combine(parsed.date(), datetime.min.time()).replace(hour=18)
            if candidate < datetime.utcnow() + timedelta(hours=1):
                return fallback.strftime("%Y-%m-%dT%H:%M")
            return f"{parsed.date().isoformat()}T18:00"
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        if parsed < datetime.utcnow() + timedelta(hours=1):
            return fallback.strftime("%Y-%m-%dT%H:%M")
        return parsed.strftime("%Y-%m-%dT%H:%M")
    except ValueError:
        return fallback.strftime("%Y-%m-%dT%H:%M")


def _parse_json_content(content: str) -> dict[str, Any]:
    normalized = content.strip()
    if normalized.startswith("```"):
        normalized = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", normalized)
        normalized = re.sub(r"\s*```$", "", normalized)
        normalized = normalized.strip()
    return json.loads(normalized)


def _link_domain_score(proof_link: str) -> int:
    url = proof_link.lower()
    if "github.com" in url or "gitlab.com" in url:
        return 32
    if "ipfs" in url or "arweave" in url:
        return 28
    if any(domain in url for domain in ("vercel.app", "netlify.app", "render.com")):
        return 24
    if url.startswith("https://"):
        return 18
    if url.startswith("http://"):
        return 10
    return 0


def _is_valid_web_url(value: str) -> bool:
    try:
        parsed = parse.urlparse(value.strip())
    except Exception:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _draft_proof_link_type(proof_link: str) -> str:
    lowered = proof_link.lower()
    if "github.com" in lowered or "gitlab.com" in lowered:
        return "repository"
    if "ipfs" in lowered or "arweave" in lowered:
        return "decentralized_storage"
    if any(domain in lowered for domain in ("vercel.app", "netlify.app", "render.com", "railway.app")):
        return "deployed_app"
    if _is_valid_web_url(proof_link):
        return "web_link"
    return "invalid"


def _http_get_json(url: str, headers: dict[str, str] | None = None) -> Any:
    req = request.Request(url, headers=headers or {}, method="GET")
    with request.urlopen(req, timeout=15, context=HTTPS_CONTEXT) as response:
        return json.loads(response.read().decode("utf-8"))


def _http_get_text(url: str, headers: dict[str, str] | None = None) -> str:
    req = request.Request(url, headers=headers or {}, method="GET")
    with request.urlopen(req, timeout=15, context=HTTPS_CONTEXT) as response:
        return response.read().decode("utf-8", errors="ignore")


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "BountyBase-AI-Validator",
    }
    if GITHUB_PAT:
        headers["Authorization"] = f"Bearer {GITHUB_PAT}"
    return headers


def _is_reviewable_code_file(name: str) -> bool:
    lowered = name.lower()
    return lowered.endswith(
        (
            ".py",
            ".js",
            ".jsx",
            ".ts",
            ".tsx",
            ".sol",
            ".rs",
            ".go",
            ".java",
            ".md",
        )
    )


def _looks_like_test_file(name: str) -> bool:
    lowered = name.lower()
    return any(
        token in lowered
        for token in ("test", "spec", "pytest", ".t.sol", ".test.", ".spec.")
    )


def _github_repo_details(proof_link: str) -> tuple[str, str] | None:
    parsed = parse.urlparse(proof_link)
    if parsed.netloc.lower() not in {"github.com", "www.github.com"}:
        return None

    segments = [segment for segment in parsed.path.split("/") if segment]
    if len(segments) < 2:
        return None
    return segments[0], segments[1]


def _build_code_signals_from_names(file_names: list[str]) -> dict[str, Any]:
    lowered_names = [name.lower() for name in file_names]
    test_files = [name for name in file_names if _looks_like_test_file(name)]
    workflow_files = [
        name for name in file_names
        if name.lower().startswith(".github/workflows/")
    ]
    manifest_files = [
        name for name in file_names
        if name.lower().endswith(("package.json", "requirements.txt", "pyproject.toml", "cargo.toml", "go.mod"))
    ]
    return {
        "testsPresent": bool(test_files),
        "testFileCount": len(test_files),
        "ciPresent": any(name in {".github", ".gitlab-ci.yml", "dockerfile"} for name in lowered_names),
        "workflowFilesPresent": bool(workflow_files),
        "workflowFileCount": len(workflow_files),
        "docsPresent": any(name.startswith("readme") or name.endswith(".md") for name in lowered_names),
        "contractsPresent": any(
            token in name for name in lowered_names for token in ("contract", ".sol", "pyteal", "teal")
        ),
        "frontendPresent": any(token in name for name in lowered_names for token in ("app", "src", "components", "next.config")),
        "backendPresent": any(token in name for name in lowered_names for token in ("backend", "api", "fastapi", "requirements")),
        "manifestFiles": manifest_files[:6],
    }


def _important_repo_paths(file_paths: list[str]) -> list[str]:
    priority_tokens = (
        "readme",
        "package.json",
        "requirements.txt",
        "pyproject.toml",
        "cargo.toml",
        "go.mod",
        ".github/workflows",
        "dockerfile",
        "next.config",
        "tsconfig",
        "contracts/",
        "src/",
        "app/",
        "components/",
        "api/",
        "backend/",
        "test",
        "spec",
    )

    ranked: list[tuple[int, str]] = []
    for path in file_paths:
        lowered = path.lower()
        score = 0
        for token in priority_tokens:
            if token in lowered:
                score += 1
        if _is_reviewable_code_file(path):
            score += 2
        if _looks_like_test_file(path):
            score += 3
        ranked.append((score, path))

    ranked.sort(key=lambda item: (-item[0], len(item[1]), item[1]))
    selected: list[str] = []
    seen: set[str] = set()
    for _, path in ranked:
        if path in seen:
            continue
        seen.add(path)
        selected.append(path)
        if len(selected) >= 8:
            break
    return selected


def _fetch_github_languages(owner: str, repo: str, headers: dict[str, str]) -> dict[str, int]:
    try:
        payload = _http_get_json(
            f"https://api.github.com/repos/{owner}/{repo}/languages",
            headers=headers,
        )
    except Exception:
        return {}
    return {str(key): int(value) for key, value in (payload or {}).items()}


def _fetch_recent_commits(owner: str, repo: str, default_branch: str, headers: dict[str, str]) -> list[dict[str, str]]:
    try:
        payload = _http_get_json(
            f"https://api.github.com/repos/{owner}/{repo}/commits?sha={parse.quote(default_branch)}&per_page=4",
            headers=headers,
        )
    except Exception:
        return []

    commits: list[dict[str, str]] = []
    for item in payload or []:
        commit = item.get("commit") or {}
        author = commit.get("author") or {}
        message = str(commit.get("message") or "").strip().splitlines()[0]
        if not message:
            continue
        commits.append(
            {
                "sha": str(item.get("sha") or "")[:7],
                "message": message[:140],
                "date": str(author.get("date") or ""),
            }
        )
    return commits


def _fetch_contents_paths(owner: str, repo: str, default_branch: str, headers: dict[str, str]) -> list[str]:
    candidate_dirs = ["", "src", "app", "components", "backend", "api", "contracts", "tests", ".github/workflows"]
    collected: list[str] = []
    seen: set[str] = set()

    for directory in candidate_dirs:
        endpoint = f"https://api.github.com/repos/{owner}/{repo}/contents"
        if directory:
            endpoint = f"{endpoint}/{parse.quote(directory)}"
        endpoint = f"{endpoint}?ref={parse.quote(default_branch)}"
        try:
            payload = _http_get_json(endpoint, headers=headers)
        except Exception:
            continue

        items = payload if isinstance(payload, list) else [payload]
        for item in items:
            path = str(item.get("path") or "").strip()
            if not path or path in seen:
                continue
            seen.add(path)
            collected.append(path)

    return collected


def _fetch_github_repo_snapshot(owner: str, repo: str, default_branch: str, headers: dict[str, str]) -> dict[str, Any]:
    repo_payload = _http_get_json(f"https://api.github.com/repos/{owner}/{repo}", headers=headers)
    try:
        tree_payload = _http_get_json(
            f"https://api.github.com/repos/{owner}/{repo}/git/trees/{default_branch}?recursive=1",
            headers=headers,
        )
        tree_items = tree_payload.get("tree") or []
        file_paths = [
            item.get("path", "")
            for item in tree_items
            if item.get("type") == "blob" and item.get("path")
        ]
    except Exception:
        file_paths = _fetch_contents_paths(owner, repo, default_branch, headers)

    code_paths = _important_repo_paths(file_paths)
    sampled_files: list[dict[str, str]] = []
    for path in code_paths:
        encoded_path = parse.quote(path)
        try:
            file_payload = _http_get_json(
                f"https://api.github.com/repos/{owner}/{repo}/contents/{encoded_path}?ref={default_branch}",
                headers=headers,
            )
        except Exception:
            continue
        download_url = file_payload.get("download_url")
        if not download_url:
            continue
        try:
            file_text = _http_get_text(download_url, headers={"User-Agent": "BountyBase-AI-Validator"})
        except Exception:
            continue
        compact_file_text = re.sub(r"\s+", " ", file_text).strip()
        if compact_file_text:
            sampled_files.append(
                {
                    "path": path,
                    "excerpt": compact_file_text[:700],
                }
            )

    return {
        "repo": repo_payload,
        "filePaths": file_paths,
        "sampledFiles": sampled_files,
        "codeSignals": _build_code_signals_from_names(file_paths[:200]),
    }


def _extract_github_evidence_bundle(proof_link: str) -> tuple[str | None, dict[str, Any] | None, dict[str, Any] | None]:
    repo_details = _github_repo_details(proof_link)
    if not repo_details:
        return None, None, None

    owner, repo = repo_details
    headers = _github_headers()

    evidence_parts: list[str] = [f"GitHub repo: {owner}/{repo}"]
    repo_context: dict[str, Any] = {
        "owner": owner,
        "repo": repo,
        "proofLink": proof_link,
    }

    try:
        repo_payload = _http_get_json(f"https://api.github.com/repos/{owner}/{repo}", headers=headers)
        description = repo_payload.get("description")
        default_branch = repo_payload.get("default_branch") or "main"
        language = repo_payload.get("language")
        repo_context.update(
            {
                "defaultBranch": default_branch,
                "description": description,
                "primaryLanguage": language,
                "topics": repo_payload.get("topics") or [],
                "homepage": repo_payload.get("homepage"),
                "license": ((repo_payload.get("license") or {}).get("spdx_id")),
                "stars": int(repo_payload.get("stargazers_count") or 0),
                "forks": int(repo_payload.get("forks_count") or 0),
                "openIssues": int(repo_payload.get("open_issues_count") or 0),
                "updatedAt": repo_payload.get("updated_at"),
                "pushedAt": repo_payload.get("pushed_at"),
                "defaultBranch": default_branch,
            }
        )
        evidence_parts.append(f"Default branch: {default_branch}")
        if description:
            evidence_parts.append(f"Repo description: {description}")
        if language:
            evidence_parts.append(f"Primary language: {language}")
        if repo_context.get("topics"):
            evidence_parts.append("Topics: " + ", ".join(repo_context["topics"][:8]))
        if repo_context.get("license"):
            evidence_parts.append(f"License: {repo_context['license']}")
        if repo_context.get("pushedAt"):
            evidence_parts.append(f"Last push: {repo_context['pushedAt']}")
    except Exception:
        default_branch = "main"
        repo_context["defaultBranch"] = default_branch

    languages = _fetch_github_languages(owner, repo, headers)
    if languages:
        repo_context["languages"] = languages
        top_languages = ", ".join(
            f"{language} ({bytes_count})"
            for language, bytes_count in list(sorted(languages.items(), key=lambda item: item[1], reverse=True))[:4]
        )
        evidence_parts.append(f"Language mix: {top_languages}")

    recent_commits = _fetch_recent_commits(owner, repo, default_branch, headers)
    if recent_commits:
        repo_context["recentCommits"] = recent_commits
        evidence_parts.append(
            "Recent commits: "
            + " | ".join(
                f"{commit['sha']} {commit['message']}" for commit in recent_commits[:4]
            )
        )

    try:
        readme_payload = _http_get_json(f"https://api.github.com/repos/{owner}/{repo}/readme", headers=headers)
        download_url = readme_payload.get("download_url")
        if download_url:
            readme_text = _http_get_text(download_url, headers={"User-Agent": "BountyBase-AI-Validator"})
            compact_readme = re.sub(r"\s+", " ", readme_text).strip()
            if compact_readme:
                evidence_parts.append(f"README excerpt: {compact_readme[:700]}")
                repo_context["readmeExcerpt"] = compact_readme[:1200]
    except Exception:
        pass

    snapshot = None
    try:
        snapshot = _fetch_github_repo_snapshot(owner, repo, default_branch, headers)
        file_paths = snapshot["filePaths"]
        if file_paths:
            evidence_parts.append(
                "Repository structure: " + ", ".join(file_paths[:12])
            )
            repo_context["topLevelPaths"] = file_paths[:20]
        for sampled_file in snapshot["sampledFiles"][:3]:
            evidence_parts.append(
                f"Sample file {sampled_file['path']}: {sampled_file['excerpt']}"
            )
        repo_context["sampledFiles"] = snapshot["sampledFiles"][:5]
    except Exception:
        snapshot = None

    code_signals = None
    if snapshot:
        code_signals = dict(snapshot["codeSignals"])
        code_signals["sampledFiles"] = [sampled_file["path"] for sampled_file in snapshot["sampledFiles"]]
        code_signals["totalFilesScanned"] = len(snapshot["filePaths"])
        code_signals["repoLanguage"] = repo_context.get("primaryLanguage")
        code_signals["repoTopics"] = repo_context.get("topics") or []
        code_signals["recentCommitCount"] = len(recent_commits)

    evidence_text = "\n".join(evidence_parts) if len(evidence_parts) > 1 else None
    return evidence_text, code_signals, repo_context


def extract_code_signals(proof_link: str) -> dict[str, Any] | None:
    _, code_signals, _ = _extract_github_evidence_bundle(proof_link)
    return code_signals


def _review_mode_for_link(proof_link: str) -> str:
    return "github_repo" if _github_repo_details(proof_link) else "generic_link"


def _extract_generic_evidence(proof_link: str) -> str | None:
    if not proof_link.startswith(("http://", "https://")):
        return None
    try:
        html = _http_get_text(
            proof_link,
            headers={"User-Agent": "BountyBase-AI-Validator"},
        )
    except Exception:
        return None

    title_match = re.search(r"<title>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    title = unescape(title_match.group(1)).strip() if title_match else ""
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return f"Reachable URL: {proof_link}"
    preview = text[:500]
    if title:
        return f"Page title: {title}\nPage preview: {preview}"
    return f"Page preview: {preview}"


def extract_proof_evidence(proof_link: str) -> str | None:
    evidence_text, _, _ = _extract_github_evidence_bundle(proof_link)
    return evidence_text or _extract_generic_evidence(proof_link)


def extract_github_context(proof_link: str) -> dict[str, Any] | None:
    _, _, github_context = _extract_github_evidence_bundle(proof_link)
    return github_context


def _build_review_rubric(
    recommendation: str | None,
    relevance_score: int,
    completeness_score: int,
    risk_score: int,
    flags: list[str],
    *,
    evidence_strength: str = "moderate",
) -> dict[str, Any]:
    return {
        "version": "2026-04-05",
        "recommendation": recommendation,
        "criteria": {
            "scopeMatch": relevance_score,
            "technicalEvidence": completeness_score,
            "deliveryQuality": _clamp_score(int((relevance_score + completeness_score) / 2)),
            "verificationReadiness": _clamp_score(100 - risk_score),
            "riskAssessment": risk_score,
        },
        "evidenceStrength": evidence_strength,
        "blockingConcerns": flags[:5],
    }


def _infer_skills_from_text(text: str) -> list[str]:
    catalog = [
        ("react", "React"),
        ("next", "Next.js"),
        ("typescript", "TypeScript"),
        ("javascript", "JavaScript"),
        ("tailwind", "Tailwind CSS"),
        ("python", "Python"),
        ("fastapi", "FastAPI"),
        ("algorand", "Algorand"),
        ("smart contract", "Smart Contracts"),
        ("supabase", "Supabase"),
        ("sql", "SQL"),
        ("api", "API Integration"),
        ("ui", "UI Design"),
        ("ux", "UX"),
        ("testing", "Testing"),
        ("docker", "Docker"),
        ("node", "Node.js"),
        ("auth", "Authentication"),
        ("wallet", "Wallet Integration"),
        ("blockchain", "Blockchain"),
    ]
    lowered = text.lower()
    matches = [label for token, label in catalog if token in lowered]
    return _normalize_skill_list(matches)


def _heuristic_bounty_blueprint(title: str, description: str) -> BountyBlueprint:
    normalized_title = re.sub(r"\s+", " ", title).strip()
    normalized_description = re.sub(r"\s+", " ", description).strip()
    combined = f"{normalized_title} {normalized_description}".lower()

    keyword_hits = sum(
        1
        for token in ("dashboard", "api", "integration", "auth", "contract", "wallet", "frontend", "backend", "database", "dao")
        if token in combined
    )
    description_length = len(normalized_description)
    if description_length > 900 or keyword_hits >= 5:
        complexity = "high"
        estimated_duration_days = 21
        reward_suggestion = 1.0
    elif description_length > 350 or keyword_hits >= 3:
        complexity = "medium"
        estimated_duration_days = 12
        reward_suggestion = 1.0
    else:
        complexity = "low"
        estimated_duration_days = 7
        reward_suggestion = 1.0

    required_skills = _infer_skills_from_text(f"{normalized_title}\n{normalized_description}")
    if not required_skills:
        required_skills = ["Product Thinking", "Implementation"]

    deadline_suggestion = _normalize_deadline_suggestion(None, estimated_duration_days)
    deliverables = _checklist_text(
        [
            "Working implementation that matches the project brief",
            "Clean source code or linked proof of work",
            "Short handoff note explaining what was built and how to verify it",
        ]
    )
    acceptance_criteria = _checklist_text(
        [
            "The delivered work covers the requested scope from the brief",
            "The proof link gives enough evidence to review and verify the work",
            "The submission demonstrates a usable final outcome rather than an incomplete draft",
        ]
    )
    summary = (
        f"Heuristic planning suggests a {complexity}-complexity bounty, around {estimated_duration_days} days of work, "
        f"with a starter reward set to {reward_suggestion:.0f} ALGO that the client can edit."
    )

    return BountyBlueprint(
        title=normalized_title,
        description=normalized_description,
        deliverables=deliverables,
        acceptance_criteria=acceptance_criteria,
        required_skills=required_skills,
        complexity=complexity,
        estimated_duration_days=_clamp_duration_days(estimated_duration_days),
        reward_suggestion=_clamp_reward_suggestion(reward_suggestion),
        deadline_suggestion=deadline_suggestion,
        provider="heuristic",
        summary=summary,
    )


def _openai_compatible_bounty_blueprint(title: str, description: str) -> BountyBlueprint:
    if not AI_VALIDATION_API_KEY:
        raise RuntimeError("AI_VALIDATION_API_KEY is required for openai_compatible generation")

    prompt = {
        "title": title,
        "projectDescription": description,
        "instructions": (
            "Return JSON only with keys: title, description, deliverables, acceptanceCriteria, requiredSkills, "
            "complexity, estimatedDurationDays, rewardSuggestion, deadlineSuggestion, summary. "
            "deliverables and acceptanceCriteria must be arrays of 3 to 5 concise, concrete checklist items. "
            "requiredSkills must be an array of short strings. complexity must be low, medium, or high. "
            "estimatedDurationDays must be a positive integer. rewardSuggestion must be a number in ALGO. "
            "deadlineSuggestion must be in YYYY-MM-DDTHH:MM format and should leave enough time to complete the work. "
            "Keep the tone practical for a freelance bounty. Avoid generic filler, avoid wrapping arrays inside strings, "
            "and make each checklist item directly testable by a client."
        ),
    }
    body = {
        "model": AI_VALIDATION_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You generate structured bounty plans for a decentralized freelance marketplace. "
                    "You suggest fields from a raw project brief, but the client remains the final editor. "
                    "Write like a strong technical project manager: concrete, scoped, and easy to review."
                ),
            },
            {"role": "user", "content": json.dumps(prompt)},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
    }
    req = request.Request(
        AI_VALIDATION_API_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {AI_VALIDATION_API_KEY}",
        },
        method="POST",
    )

    try:
        with request.urlopen(req, timeout=20, context=HTTPS_CONTEXT) as response:
            payload = json.loads(response.read().decode("utf-8"))
        content = payload["choices"][0]["message"]["content"]
        blueprint = _parse_json_content(content)
    except error.HTTPError as exc:
        raise RuntimeError(f"AI provider rejected the request with status {exc.code}") from exc
    except Exception as exc:
        raise RuntimeError("AI bounty planning request failed") from exc

    required_skills = _normalize_skill_list([str(skill) for skill in (blueprint.get("requiredSkills") or [])])
    if not required_skills:
        required_skills = _infer_skills_from_text(f"{title}\n{description}")

    complexity = str(blueprint.get("complexity") or "medium").lower()
    if complexity not in {"low", "medium", "high"}:
        complexity = "medium"

    estimated_duration_days = _clamp_duration_days(int(blueprint.get("estimatedDurationDays") or 10))
    reward_suggestion = 1.0
    deadline_suggestion = _normalize_deadline_suggestion(
        str(blueprint.get("deadlineSuggestion") or ""),
        estimated_duration_days,
    )

    heuristic_blueprint = _heuristic_bounty_blueprint(title, description)

    return BountyBlueprint(
        title=str(blueprint.get("title") or title).strip(),
        description=str(blueprint.get("description") or description).strip(),
        deliverables=_checklist_text(
            blueprint.get("deliverables"),
            _normalize_checklist_items(heuristic_blueprint.deliverables),
        )
        or heuristic_blueprint.deliverables,
        acceptance_criteria=_checklist_text(
            blueprint.get("acceptanceCriteria"),
            _normalize_checklist_items(heuristic_blueprint.acceptance_criteria),
        )
        or heuristic_blueprint.acceptance_criteria,
        required_skills=required_skills,
        complexity=complexity,
        estimated_duration_days=estimated_duration_days,
        reward_suggestion=reward_suggestion,
        deadline_suggestion=deadline_suggestion,
        provider="openai_compatible",
        summary=(
            str(blueprint.get("summary") or "AI suggested a structured bounty plan.").strip()
            + " Default reward has been set to 1 ALGO and can be edited by the client."
        ),
    )


def generate_bounty_blueprint(title: str, description: str) -> dict[str, Any]:
    normalized_title = re.sub(r"\s+", " ", title).strip()
    normalized_description = re.sub(r"\s+", " ", description).strip()

    if not AI_VALIDATION_ENABLED:
        return _heuristic_bounty_blueprint(normalized_title, normalized_description).to_payload()

    if AI_VALIDATION_PROVIDER == "openai_compatible":
        try:
            return _openai_compatible_bounty_blueprint(normalized_title, normalized_description).to_payload()
        except Exception as exc:
            fallback = _heuristic_bounty_blueprint(normalized_title, normalized_description)
            payload = fallback.to_payload()
            payload["provider"] = "heuristic_fallback"
            payload["summary"] = (
                "Model-backed planning is temporarily unavailable, so a heuristic project plan was generated instead. "
                + payload["summary"]
            )
            payload["warning"] = str(exc)
            return payload

    return _heuristic_bounty_blueprint(normalized_title, normalized_description).to_payload()


def _heuristic_review(bounty: dict, submission: dict) -> ValidationReview:
    bounty_title = str(bounty.get("title") or "")
    bounty_description = str(bounty.get("description") or "")
    submission_description = str(submission.get("description") or "")
    proof_link = str(submission.get("proofLink") or "")
    evidence_preview, code_signals, github_context = _extract_github_evidence_bundle(proof_link)
    if not evidence_preview:
        evidence_preview = _extract_generic_evidence(proof_link)

    bounty_tokens = _tokenize(f"{bounty_title} {bounty_description}")
    submission_tokens = _tokenize(submission_description)
    overlap = len(bounty_tokens & submission_tokens)
    overlap_ratio = overlap / max(len(bounty_tokens), 1)

    flags: list[str] = []

    relevance_score = _clamp_score(int(35 + overlap_ratio * 55))
    if overlap < 3:
        flags.append("Low keyword overlap with the bounty brief")
        relevance_score = min(relevance_score, 54)

    description_length = len(submission_description.strip())
    completeness_score = 15
    if description_length >= 500:
        completeness_score += 45
    elif description_length >= 250:
        completeness_score += 34
    elif description_length >= 120:
        completeness_score += 24
    elif description_length >= 60:
        completeness_score += 14
    else:
        flags.append("Submission description is very short")

    completeness_score += _link_domain_score(proof_link)
    if not proof_link.startswith(("http://", "https://")):
        flags.append("Proof link is missing a valid URL format")

    if proof_link and "github.com" not in proof_link.lower() and "ipfs" not in proof_link.lower():
        flags.append("Proof link is not a code repository or decentralized storage link")

    if any(term in proof_link.lower() for term in ("localhost", "127.0.0.1", "example.com")):
        flags.append("Proof link looks like a placeholder or local-only URL")

    completeness_score = _clamp_score(completeness_score)

    risk_score = 18
    if description_length < 80:
        risk_score += 28
    if "example.com" in proof_link.lower():
        risk_score += 30
    if "github.com" not in proof_link.lower() and "ipfs" not in proof_link.lower():
        risk_score += 12
    if overlap < 3:
        risk_score += 18
    if overlap_ratio > 0.2 and description_length >= 120:
        risk_score -= 10
    if evidence_preview:
        completeness_score = _clamp_score(completeness_score + 10)
        risk_score = max(0, risk_score - 8)
    else:
        flags.append("AI could not extract visible evidence from the proof link")
    risk_score = _clamp_score(risk_score)

    if code_signals:
        if code_signals.get("testsPresent"):
            completeness_score = _clamp_score(completeness_score + 8)
            risk_score = max(0, risk_score - 6)
        else:
            flags.append("Repository does not expose obvious test files")

        if code_signals.get("ciPresent"):
            completeness_score = _clamp_score(completeness_score + 4)
        else:
            flags.append("Repository does not expose obvious CI or build automation files")

        if code_signals.get("contractsPresent"):
            relevance_score = _clamp_score(relevance_score + 6)

    if risk_score >= 65:
        recommendation = HIGH_RISK
    elif relevance_score >= 65 and completeness_score >= 60 and risk_score <= 40:
        recommendation = RECOMMENDED
    else:
        recommendation = NEEDS_REVIEW

    confidence = _clamp_score(int((relevance_score + completeness_score + (100 - risk_score)) / 3))
    summary = (
        f"AI advisory review sees {recommendation.replace('_', ' ')}. "
        f"Relevance {relevance_score}/100, completeness {completeness_score}/100, risk {risk_score}/100."
    )
    rubric = _build_review_rubric(
        recommendation,
        relevance_score,
        completeness_score,
        risk_score,
        flags,
        evidence_strength="strong" if github_context else "limited",
    )

    return ValidationReview(
        provider="heuristic",
        status="completed",
        review_mode=_review_mode_for_link(proof_link),
        recommendation=recommendation,
        summary=summary,
        confidence=confidence,
        relevance_score=relevance_score,
        completeness_score=completeness_score,
        risk_score=risk_score,
        flags=flags,
        evidence_preview=evidence_preview,
        code_signals=code_signals,
        raw_response={
            "rubric": rubric,
            "githubContext": github_context,
            "overlap": overlap,
            "overlapRatio": round(overlap_ratio, 4),
            "descriptionLength": description_length,
        },
    )


def _fast_draft_review(bounty: dict, submission: dict) -> ValidationReview:
    bounty_title = str(bounty.get("title") or "")
    bounty_description = str(bounty.get("description") or "")
    submission_description = str(submission.get("description") or "")
    proof_link = str(submission.get("proofLink") or "")

    bounty_tokens = _tokenize(f"{bounty_title} {bounty_description}")
    submission_tokens = _tokenize(submission_description)
    overlap = len(bounty_tokens & submission_tokens)
    overlap_ratio = overlap / max(len(bounty_tokens), 1)
    proof_link_type = _draft_proof_link_type(proof_link)
    url_valid = _is_valid_web_url(proof_link)

    flags: list[str] = []
    evidence_findings: list[str] = []
    missing_evidence: list[str] = []
    next_actions: list[str] = []
    relevance_score = _clamp_score(int(35 + overlap_ratio * 55))
    if overlap < 3:
        flags.append("Draft has low keyword overlap with the bounty brief")
        relevance_score = min(relevance_score, 54)
        missing_evidence.append("The draft description does not yet clearly map the work back to the bounty scope")
        next_actions.append("Rewrite the draft description so it directly mentions the main deliverables and user outcome")
    else:
        evidence_findings.append(
            f"The draft language aligns with the brief using roughly {overlap} shared project terms"
        )

    description_length = len(submission_description.strip())
    completeness_score = 10
    if description_length >= 500:
        completeness_score += 42
        evidence_findings.append("The draft includes a detailed implementation summary with strong review context")
    elif description_length >= 250:
        completeness_score += 30
        evidence_findings.append("The draft gives a reasonably detailed explanation of what was built")
    elif description_length >= 120:
        completeness_score += 20
        evidence_findings.append("The draft includes a basic implementation summary")
    elif description_length >= 60:
        completeness_score += 10
        missing_evidence.append("The implementation summary is still thin and may not be enough for confident client review")
        next_actions.append("Add concrete implementation details, completed features, and verification steps")
    else:
        flags.append("Draft description is still very short")
        missing_evidence.append("The draft description is too short to explain what was actually built")
        next_actions.append("Expand the draft with completed features, tech used, and how the client can verify the work")

    completeness_score += _link_domain_score(proof_link)
    if not url_valid:
        flags.append("Proof link is missing a valid URL format")
        missing_evidence.append("The proof link is not yet a valid public URL")
        next_actions.append("Replace the proof link with a working public GitHub, IPFS, or deployed-app URL")
    elif proof_link_type == "repository":
        evidence_findings.append("A repository-style proof link is present, which is usually good for code review")
    elif proof_link_type == "decentralized_storage":
        evidence_findings.append("A decentralized proof link is present and can support verifiable delivery")
    elif proof_link_type == "deployed_app":
        evidence_findings.append("A deployed app link is present, which helps reviewers test the output quickly")
    else:
        evidence_findings.append("A public web proof link is present")

    risk_score = 20
    if description_length < 80:
        risk_score += 20
    if proof_link_type not in {"repository", "decentralized_storage", "deployed_app"}:
        risk_score += 10
        flags.append("Draft proof link is not yet a repository or decentralized storage link")
        missing_evidence.append("The current proof link does not yet look like a strong technical review source")
        next_actions.append("Use a GitHub repo, deployed demo, or decentralized artifact link before final submit")
    if any(term in proof_link.lower() for term in ("localhost", "127.0.0.1", "example.com")):
        risk_score += 25
        flags.append("Proof link still looks like a placeholder or local-only URL")
        missing_evidence.append("The proof link still appears to be a placeholder or local-only address")
    if overlap < 3:
        risk_score += 18

    completeness_score = _clamp_score(completeness_score)
    risk_score = _clamp_score(risk_score)

    if risk_score >= 65:
        recommendation = HIGH_RISK
    elif relevance_score >= 65 and completeness_score >= 60 and risk_score <= 40:
        recommendation = RECOMMENDED
    else:
        recommendation = NEEDS_REVIEW

    confidence = _clamp_score(int((relevance_score + completeness_score + (100 - risk_score)) / 3))
    rubric = _build_review_rubric(
        recommendation,
        relevance_score,
        completeness_score,
        risk_score,
        flags,
        evidence_strength="draft",
    )

    if not next_actions and recommendation != RECOMMENDED:
        next_actions.append("Tighten the draft so the proof link and description clearly show a reviewable final outcome")

    if recommendation == RECOMMENDED:
        summary = (
            "The draft already looks close to final submission quality. "
            "It shows good scope alignment, enough implementation detail, and a reviewable proof link."
        )
    elif recommendation == HIGH_RISK:
        summary = (
            "The draft still has major review blockers. "
            "The current description or proof link is too weak, placeholder-like, or too disconnected from the bounty scope."
        )
    else:
        strongest_signal = evidence_findings[0] if evidence_findings else "There are some useful early signals in the draft"
        biggest_gap = missing_evidence[0] if missing_evidence else "the client still needs clearer proof before approval"
        summary = f"{strongest_signal}. The main gap right now is that {biggest_gap.lower()}."

    return ValidationReview(
        provider="heuristic_draft",
        status="completed",
        review_mode="draft_fast_review",
        recommendation=recommendation,
        summary=summary,
        confidence=confidence,
        relevance_score=relevance_score,
        completeness_score=completeness_score,
        risk_score=risk_score,
        flags=flags,
        evidence_preview=None,
        code_signals=None,
        raw_response={
            "mode": "draft_fast_review",
            "overlap": overlap,
            "overlapRatio": round(overlap_ratio, 4),
            "descriptionLength": description_length,
            "proofLinkType": proof_link_type,
            "evidenceFindings": evidence_findings[:4],
            "missingEvidence": missing_evidence[:4],
            "nextActions": next_actions[:4],
            "rubric": rubric,
        },
    )


def _openai_compatible_review(bounty: dict, submission: dict) -> ValidationReview:
    if not AI_VALIDATION_API_KEY:
        raise RuntimeError("AI_VALIDATION_API_KEY is required for openai_compatible validation")

    proof_link = str(submission.get("proofLink") or "")
    evidence_preview, code_signals, github_context = _extract_github_evidence_bundle(proof_link)
    if not evidence_preview:
        evidence_preview = _extract_generic_evidence(proof_link)
    prompt = {
        "bounty": {
            "title": bounty.get("title"),
            "description": bounty.get("description"),
            "reward": bounty.get("reward"),
            "deadline": bounty.get("deadline"),
        },
        "submission": {
            "description": submission.get("description"),
            "proofLink": submission.get("proofLink"),
            "submitter": submission.get("submitter"),
        },
        "proofEvidence": evidence_preview,
        "codeSignals": code_signals,
        "githubContext": github_context,
        "instructions": (
            "Return JSON only with keys: recommendation, summary, confidence, relevanceScore, "
            "completenessScore, riskScore, flags, evidenceFindings, missingEvidence, rubric. "
            "recommendation must be one of recommended, needs_review, high_risk. confidence and scores "
            "must be integers 0-100. flags, evidenceFindings, and missingEvidence must be arrays of short strings. "
            "rubric must be an object with keys scopeMatch, technicalEvidence, deliveryQuality, verificationReadiness, riskAssessment. "
            "Each rubric value must be an integer 0-100. Evaluate the proof link conservatively. "
            "If the proof link is a GitHub repository, use the repository context, recent commits, structure, tests, "
            "manifests, and sampled files to judge whether the work plausibly matches the bounty. "
            "Base your scoring on verifiable evidence, not optimistic assumptions. "
            "If evidence is thin or indirect, lower confidence and completeness. "
            "The summary must be 2 to 4 sentences and should mention what evidence was found, what is still missing, "
            "and the main reason for the recommendation."
        ),
    }
    body = {
        "model": AI_VALIDATION_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are an AI validation assistant for a freelance bounty marketplace. "
                    "You only provide advisory analysis and must never claim final authority. "
                    "Be skeptical, prefer grounded evidence from the repository, and avoid over-crediting vague submissions. "
                    "When code is involved, reason like a careful senior code reviewer: check for implementation signals, "
                    "tests, runnable structure, documentation, and proof that the delivered work matches the bounty scope."
                ),
            },
            {"role": "user", "content": json.dumps(prompt)},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
    }
    req = request.Request(
        AI_VALIDATION_API_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {AI_VALIDATION_API_KEY}",
        },
        method="POST",
    )

    try:
        with request.urlopen(req, timeout=20, context=HTTPS_CONTEXT) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        raise RuntimeError(f"AI provider rejected the request with status {exc.code}") from exc
    except Exception as exc:
        raise RuntimeError("AI provider request failed") from exc

    try:
        content = payload["choices"][0]["message"]["content"]
        review = _parse_json_content(content)
    except Exception as exc:
        raise RuntimeError("AI provider returned an unreadable response") from exc

    recommendation = review.get("recommendation")
    if recommendation not in {RECOMMENDED, NEEDS_REVIEW, HIGH_RISK}:
        recommendation = NEEDS_REVIEW

    rubric = review.get("rubric") or {}
    normalized_rubric = {
        "scopeMatch": _clamp_score(int(rubric.get("scopeMatch") or review.get("relevanceScore") or 0)),
        "technicalEvidence": _clamp_score(int(rubric.get("technicalEvidence") or review.get("completenessScore") or 0)),
        "deliveryQuality": _clamp_score(int(rubric.get("deliveryQuality") or review.get("completenessScore") or 0)),
        "verificationReadiness": _clamp_score(int(rubric.get("verificationReadiness") or (100 - int(review.get("riskScore") or 0)))),
        "riskAssessment": _clamp_score(int(rubric.get("riskAssessment") or review.get("riskScore") or 0)),
    }

    return ValidationReview(
        provider="openai_compatible",
        status="completed",
        review_mode=_review_mode_for_link(proof_link),
        recommendation=recommendation,
        summary=str(review.get("summary") or "AI advisory review completed."),
        confidence=_clamp_score(int(review.get("confidence") or 0)),
        relevance_score=_clamp_score(int(review.get("relevanceScore") or 0)),
        completeness_score=_clamp_score(int(review.get("completenessScore") or 0)),
        risk_score=_clamp_score(int(review.get("riskScore") or 0)),
        flags=[str(flag) for flag in (review.get("flags") or [])],
        evidence_preview=evidence_preview,
        code_signals=code_signals,
        raw_response={
            "providerPayload": payload,
            "githubContext": github_context,
            "evidenceFindings": [str(item) for item in (review.get("evidenceFindings") or [])],
            "missingEvidence": [str(item) for item in (review.get("missingEvidence") or [])],
            "rubric": normalized_rubric,
        },
    )


def generate_ai_review(bounty: dict, submission: dict) -> ValidationReview:
    if not AI_VALIDATION_ENABLED:
        return ValidationReview(
            provider="disabled",
            status="skipped",
            review_mode="disabled",
            recommendation=None,
            summary="AI validation is disabled for this environment.",
            confidence=0,
            relevance_score=0,
            completeness_score=0,
            risk_score=0,
            flags=[],
        )

    if AI_VALIDATION_PROVIDER == "openai_compatible":
        try:
            return _openai_compatible_review(bounty, submission)
        except Exception as exc:
            fallback_review = _heuristic_review(bounty, submission)
            fallback_flags = list(fallback_review.flags)
            fallback_flags.insert(
                0,
                f"Model-backed AI review unavailable: {exc}. Showing heuristic fallback instead.",
            )
            return ValidationReview(
                provider="heuristic_fallback",
                status="completed",
                review_mode=fallback_review.review_mode,
                recommendation=fallback_review.recommendation,
                summary=(
                    "Model-backed AI review is temporarily unavailable, so a heuristic advisory review was used. "
                    + fallback_review.summary
                ),
                confidence=fallback_review.confidence,
                relevance_score=fallback_review.relevance_score,
                completeness_score=fallback_review.completeness_score,
                risk_score=fallback_review.risk_score,
                flags=fallback_flags,
                evidence_preview=fallback_review.evidence_preview,
                code_signals=fallback_review.code_signals,
                raw_response={
                    "fallbackReason": str(exc),
                    "fallbackProvider": "heuristic",
                },
            )

    return _heuristic_review(bounty, submission)


def generate_submission_review_payload(
    bounty: dict,
    submission: dict,
    *,
    draft_mode: bool = False,
) -> dict[str, Any]:
    try:
        review = _fast_draft_review(bounty, submission) if draft_mode else generate_ai_review(bounty, submission)
    except Exception as exc:
        review = ValidationReview(
            provider=AI_VALIDATION_PROVIDER or "heuristic",
            status="failed",
            review_mode="failed",
            recommendation=None,
            summary=f"AI validation could not complete: {exc}",
            confidence=0,
            relevance_score=0,
            completeness_score=0,
            risk_score=0,
            flags=["AI validation failed and needs a manual re-run"],
            evidence_preview=None,
        )
    return review.to_payload()


def create_or_update_submission_ai_review(bounty: dict, submission: dict) -> dict[str, Any]:
    review_row = {
        "submissionId": submission["id"],
        "bountyId": submission["bountyId"],
        **generate_submission_review_payload(bounty, submission),
    }

    try:
        response = (
            supabase.table("ai_reviews")
            .upsert(review_row, on_conflict="submissionId")
            .execute()
        )
        return (response.data or [review_row])[0]
    except Exception as exc:
        message = str(exc)
        if "PGRST204" not in message and "schema cache" not in message:
            raise
        return _retry_ai_review_upsert_without_missing_columns(review_row, message)


def refresh_submission_ai_review(submission_id: str) -> dict[str, Any]:
    submission_res = (
        supabase.table("submissions")
        .select("*")
        .eq("id", submission_id)
        .limit(1)
        .execute()
    )
    if not submission_res.data:
        raise HTTPException(status_code=404, detail="Submission not found")

    submission = submission_res.data[0]
    bounty_res = (
        supabase.table("bounties")
        .select("id, title, description, reward, deadline, creator, escrowMode, contractAppId")
        .eq("id", submission["bountyId"])
        .limit(1)
        .execute()
    )
    if not bounty_res.data:
        raise HTTPException(status_code=404, detail="Bounty not found for this submission")

    return create_or_update_submission_ai_review(bounty_res.data[0], submission)


def get_ai_reviews_by_submission_ids(submission_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not submission_ids:
        return {}

    response = (
        supabase.table("ai_reviews")
        .select("*")
        .in_("submissionId", submission_ids)
        .execute()
    )
    return {
        row["submissionId"]: row
        for row in (response.data or [])
        if row.get("submissionId")
    }
