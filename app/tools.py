"""Tools for the oversight workflow. Plain Python; the agent, the REST API and the MCP server all call these.

Scope comes from the verified principal (X-Principal-Id, set by the gateway), never from the model.
Every rule is a named rule ID, so each reason can be checked against the rule that produced it.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Any

from app.store import Store

ROLE_CASEWORKER = "caseworker"
ROLE_OVERSIGHT = "oversight_lead"
ALL_ROLES = {ROLE_CASEWORKER, ROLE_OVERSIGHT}
OUTCOMES = ("approve", "deny", "refer")
ACTIONS = ("accept", "change", "reject")
ACTION_STATUS = {"accept": "accepted", "change": "changed", "reject": "rejected"}
INCOME_LIMIT = 2500.0
AMOUNT_LIMIT = 1000.0
WEEK_RE = re.compile(r"\d{4}-W\d{2}")

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_RE = re.compile(r"\b\d{3}[-. ]\d{3}[-. ]\d{4}\b")
NINO_RE = re.compile(r"\b[A-Z]{2}\d{6}[A-D]\b")  # national-insurance style identifier (synthetic)

# rule id -> wording, weight in the risk score, and the outcome a failed rule suggests
RULES: dict[str, dict[str, Any]] = {
    "ELIG-01": {"fails": "Household income is above the eligibility limit",
                "passes": "Household income is within the eligibility limit", "weight": 3, "suggests": "deny"},
    "AMT-01": {"fails": "Requested amount is above the second-look limit",
               "passes": "Requested amount is within the second-look limit", "weight": 2, "suggests": None},
    "APP-01": {"fails": "An appeal on this case is open",
               "passes": "No appeal is open on this case", "weight": 2, "suggests": None},
    "DOC-01": {"fails": "A required document is missing",
               "passes": "All required documents are present", "weight": 2, "suggests": "refer"},
}


class ToolError(Exception):
    """A refused or failed action. `code` maps to an HTTP status in the API."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(UTC)


def mask_pii(text: str) -> str:
    """Mask emails, phone numbers and national-insurance style ids before any reply or storage."""
    text = EMAIL_RE.sub("[email masked]", text)
    text = PHONE_RE.sub("[phone masked]", text)
    return NINO_RE.sub("[id masked]", text)


def require_role(store: Store, principal_id: str | None, roles: set[str]) -> dict[str, Any]:
    """Deny by default: unknown principals and principals without one of `roles` are refused."""
    if not principal_id:
        raise ToolError("unauthenticated", "principal header is required")
    staff = store.get("staff", principal_id)
    if staff is None or staff["role"] not in roles:
        raise ToolError("forbidden", "principal is not allowed to perform this action")
    return staff


def evaluate_rules(case: dict[str, Any]) -> list[dict[str, Any]]:
    failed = {
        "ELIG-01": case["household_income"] > INCOME_LIMIT,
        "AMT-01": case["amount"] > AMOUNT_LIMIT,
        "APP-01": bool(case["open_appeal"]),
        "DOC-01": not case["documents_complete"],
    }
    return [{"rule_id": rid, "failed": failed[rid], **RULES[rid]} for rid in RULES]


def draft_decision(case: dict[str, Any]) -> dict[str, Any]:
    """Propose an outcome and reasons. Every reason line starts with the rule ID that produced it."""
    results = evaluate_rules(case)
    fired = [r for r in results if r["failed"]]
    if any(r["suggests"] == "deny" for r in fired):
        outcome = "deny"
    elif any(r["suggests"] == "refer" for r in fired):
        outcome = "refer"
    else:
        outcome = "approve"
    reasons = [
        f"[{r['rule_id']}] {r['fails'] if r['failed'] else r['passes']}" for r in results
    ]
    return {
        "case_id": case["id"], "outcome": outcome, "risk": sum(r["weight"] for r in fired),
        "reasons": reasons, "rules_fired": [r["rule_id"] for r in fired],
    }


def get_case(store: Store, principal_id: str | None, case_id: str) -> dict[str, Any]:
    require_role(store, principal_id, ALL_ROLES)
    case = store.get("case", case_id)
    if case is None:
        raise ToolError("not_found", "case not found")
    return case


def list_cases(store: Store, principal_id: str | None) -> list[dict[str, Any]]:
    require_role(store, principal_id, {ROLE_CASEWORKER})
    return store.list("case")


def set_case_state(store: Store, case_id: str, status: str, outcome: str | None, draft_outcome: str) -> dict[str, Any]:
    case = store.get("case", case_id)
    if case is None:
        raise ToolError("not_found", "case not found")
    case.update(status=status, effective_outcome=outcome, draft_outcome=draft_outcome)
    return store.put("case", case)


def enqueue_review(store: Store, case: dict[str, Any], draft: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    return store.put("review", {
        "case_id": case["id"], "status": "pending", "outcome": draft["outcome"], "final_outcome": None,
        "risk": draft["risk"], "reasons": draft["reasons"], "created_at": _now(now).isoformat(),
        "decided_at": None, "reviewer": None, "reason": None,
    })


def list_queue(store: Store, principal_id: str | None, now: datetime | None = None) -> list[dict[str, Any]]:
    """Pending reviews, oldest first, each with its age in hours."""
    require_role(store, principal_id, ALL_ROLES)
    current = _now(now)
    pending = [r for r in store.list("review") if r["status"] == "pending"]
    pending.sort(key=lambda r: r["created_at"])
    for review in pending:
        created = datetime.fromisoformat(review["created_at"])
        review["age_hours"] = round((current - created).total_seconds() / 3600, 2)
    return pending


def decide_review(store: Store, principal_id: str | None, review_id: str, action: str, reason: str,
                  outcome: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """A caseworker accepts, changes or rejects a draft. The reason is required and recorded."""
    require_role(store, principal_id, {ROLE_CASEWORKER})
    if action not in ACTIONS:
        raise ToolError("invalid", f"action must be one of {', '.join(ACTIONS)}")
    if not reason or not reason.strip():
        raise ToolError("invalid", "a reason is required")
    if action == "change" and outcome not in OUTCOMES:
        raise ToolError("invalid", f"change needs an outcome of {', '.join(OUTCOMES)}")
    review = store.get("review", review_id)
    if review is None:
        raise ToolError("not_found", "review not found")
    if review["status"] != "pending":
        raise ToolError("conflict", "review has already been decided")

    final = {"accept": review["outcome"], "change": outcome, "reject": None}[action]
    review.update(status=ACTION_STATUS[action], final_outcome=final, reviewer=principal_id,
                  reason=mask_pii(reason.strip()), decided_at=_now(now).isoformat())
    store.put("review", review)

    case = store.get("case", review["case_id"])
    if action == "reject":
        case.update(status="returned", effective_outcome=None)   # no effect; back for a new draft
    else:
        case.update(status="effective_reviewed", effective_outcome=final)
    store.put("case", case)
    record_event(store, "review_decided", principal_id, f"{review_id}:{action}")
    return review


def validate_week(week: str) -> str:
    if not WEEK_RE.fullmatch(week):
        raise ToolError("invalid", "week must look like 2026-W03")
    return week


def sample_score(case_id: str, week: str) -> float:
    """Stable pseudo-random score in [0, 1) for (week, case): the same week always draws the same sample."""
    return int(hashlib.sha256(f"{week}:{case_id}".encode()).hexdigest()[:8], 16) / 2**32


def draw_oversight_sample(store: Store, principal_id: str | None, week: str, fraction: float,
                          now: datetime | None = None) -> dict[str, Any]:
    """Draw the weekly oversight sample from auto-accepted drafts. Drawing twice returns the same record."""
    require_role(store, principal_id, {ROLE_OVERSIGHT})
    week = validate_week(week)
    existing = store.get("sample", week)
    if existing is not None:
        return existing
    candidates = [c for c in store.list("case") if c["status"] == "effective_auto"]
    chosen = sorted(c["id"] for c in candidates if sample_score(c["id"], week) < fraction)
    record = store.put("sample", {
        "id": week, "week": week, "case_ids": chosen, "candidates": len(candidates),
        "fraction": fraction, "drawn_by": principal_id, "drawn_at": _now(now).isoformat(),
    })
    record_event(store, "oversight_sample_drawn", principal_id, week)
    return record


def list_samples(store: Store, principal_id: str | None) -> list[dict[str, Any]]:
    require_role(store, principal_id, {ROLE_OVERSIGHT})
    return sorted(store.list("sample"), key=lambda s: s["week"])


def record_event(store: Store, action: str, principal_id: str | None, detail: str) -> None:
    store.put("event", {"action": action, "principal_id": principal_id, "detail": mask_pii(detail)})
