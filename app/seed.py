"""Demo data: synthetic benefit cases and staff. No real citizen data; contact details use example.test."""

from __future__ import annotations

from app.store import Store

STAFF = [
    {"id": "CW-001", "name": "Synthetic Caseworker", "role": "caseworker"},
    {"id": "OL-001", "name": "Synthetic Oversight Lead", "role": "oversight_lead"},
]


def make_cases(count: int = 40) -> list[dict]:
    cases = []
    for i in range(1, count + 1):
        cases.append({
            "id": f"CASE-{i:04d}",
            "applicant": f"Applicant {i:04d}",
            "household_income": float(1200 + (i * 137) % 2000),
            "amount": float(300 + (i * 71) % 1500),
            "open_appeal": i % 9 == 0,
            "documents_complete": i % 7 != 0,
            "notes": f"Contact applicant{i:04d}@example.test or 555-010-{i:04d}",
            "status": "new",
            "effective_outcome": None,
            "draft_outcome": None,
        })
    return cases


def seed(store: Store) -> None:
    if store.list("staff"):
        return
    for person in STAFF:
        store.put("staff", person)
    for case in make_cases():
        store.put("case", case)
