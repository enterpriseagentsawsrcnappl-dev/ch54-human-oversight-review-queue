from datetime import UTC, datetime, timedelta

import pytest

from app import tools
from app.seed import make_cases, seed
from app.store import MemoryStore
from app.tools import ToolError
from tests.unit.conftest import CASEWORKER, OVERSIGHT, make_case


def test_pii_email_phone_and_identifier_are_masked():
    text = "Mail a.b@example.test or call 555-010-1234, ref AB123456C"
    masked = tools.mask_pii(text)
    assert "example.test" not in masked and "555-010-1234" not in masked and "AB123456C" not in masked


def test_income_above_limit_fires_rule_and_drafts_deny():
    draft = tools.draft_decision(make_case(household_income=3000.0))
    assert draft["outcome"] == "deny" and "ELIG-01" in draft["rules_fired"] and draft["risk"] == 3


def test_every_reason_line_cites_a_rule_id():
    draft = tools.draft_decision(make_case(open_appeal=True, documents_complete=False))
    assert len(draft["reasons"]) == len(tools.RULES)
    for line in draft["reasons"]:
        assert line.startswith("[") and line[1:line.index("]")] in tools.RULES


def test_clean_case_is_approved_with_zero_risk():
    draft = tools.draft_decision(make_case())
    assert draft["outcome"] == "approve" and draft["risk"] == 0 and draft["rules_fired"] == []


def test_missing_document_drafts_refer():
    draft = tools.draft_decision(make_case(documents_complete=False))
    assert draft["outcome"] == "refer" and draft["risk"] == 2


def test_unknown_principal_is_denied_by_default(store):
    with pytest.raises(ToolError) as err:
        tools.require_role(store, "NOBODY", {"caseworker"})
    assert err.value.code == "forbidden"


def test_missing_principal_is_unauthenticated(store):
    with pytest.raises(ToolError) as err:
        tools.require_role(store, None, {"caseworker"})
    assert err.value.code == "unauthenticated"


def test_queue_shows_age_of_each_pending_item(store):
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    case = make_case(id="CASE-Q1")
    store.put("case", case)
    tools.enqueue_review(store, case, tools.draft_decision(make_case(documents_complete=False, id="CASE-Q1")), t0)
    items = tools.list_queue(store, CASEWORKER, t0 + timedelta(hours=5, minutes=30))
    assert items[0]["age_hours"] == 5.5


def test_queue_is_visible_to_oversight_lead_but_not_to_strangers(store):
    assert tools.list_queue(store, OVERSIGHT) == []
    with pytest.raises(ToolError):
        tools.list_queue(store, "NOBODY")


def _queued(store, case_id="CASE-D1"):
    case = make_case(id=case_id, documents_complete=False)
    store.put("case", case)
    draft = tools.draft_decision(case)
    case.update(status="queued_for_review")
    store.put("case", case)
    return tools.enqueue_review(store, case, draft)


def test_decision_requires_the_caseworker_role(store):
    review = _queued(store)
    with pytest.raises(ToolError) as err:
        tools.decide_review(store, OVERSIGHT, review["id"], "accept", "documents are fine now")
    assert err.value.code == "forbidden"


def test_decision_requires_a_reason(store):
    review = _queued(store)
    with pytest.raises(ToolError) as err:
        tools.decide_review(store, CASEWORKER, review["id"], "accept", "   ")
    assert err.value.code == "invalid"


def test_change_needs_a_valid_outcome(store):
    review = _queued(store)
    with pytest.raises(ToolError):
        tools.decide_review(store, CASEWORKER, review["id"], "change", "reason", outcome=None)


def test_decided_review_cannot_be_decided_again(store):
    review = _queued(store)
    tools.decide_review(store, CASEWORKER, review["id"], "accept", "checked the file")
    with pytest.raises(ToolError) as err:
        tools.decide_review(store, CASEWORKER, review["id"], "reject", "second thoughts")
    assert err.value.code == "conflict"


def test_reject_returns_case_without_effect(store):
    review = _queued(store, "CASE-D2")
    tools.decide_review(store, CASEWORKER, review["id"], "reject", "wrong file")
    case = store.get("case", "CASE-D2")
    assert case["status"] == "returned" and case["effective_outcome"] is None


def test_decision_records_reviewer_and_reason(store):
    review = _queued(store, "CASE-D3")
    done = tools.decide_review(store, CASEWORKER, review["id"], "change", "email a.b@example.test asked", outcome="approve")
    assert done["status"] == "changed" and done["final_outcome"] == "approve" and done["reviewer"] == CASEWORKER
    assert "example.test" not in done["reason"]


def test_oversight_sample_is_drawn_for_the_week_and_is_idempotent(store):
    first = tools.draw_oversight_sample(store, OVERSIGHT, "2026-W03", 0.5)
    second = tools.draw_oversight_sample(store, OVERSIGHT, "2026-W03", 0.5)
    assert first == second and first["week"] == "2026-W03"


def test_oversight_sample_differs_between_weeks(store):
    for i in range(200):
        store.put("case", make_case(id=f"CASE-W{i:03d}", status="effective_auto"))
    a = tools.draw_oversight_sample(store, OVERSIGHT, "2026-W01", 0.2)["case_ids"]
    b = tools.draw_oversight_sample(store, OVERSIGHT, "2026-W02", 0.2)["case_ids"]
    assert a and b and a != b


def test_sample_draw_needs_the_oversight_role(store):
    with pytest.raises(ToolError) as err:
        tools.draw_oversight_sample(store, CASEWORKER, "2026-W03", 0.05)
    assert err.value.code == "forbidden"


def test_sample_week_must_be_an_iso_week(store):
    with pytest.raises(ToolError) as err:
        tools.draw_oversight_sample(store, OVERSIGHT, "March", 0.05)
    assert err.value.code == "invalid"


def test_oversight_sample_is_about_five_percent_of_auto_accepted_drafts():
    store = MemoryStore()
    seed(store)
    for i in range(2000):
        store.put("case", make_case(id=f"CASE-{i:05d}", status="effective_auto"))
    chosen = tools.draw_oversight_sample(store, OVERSIGHT, "2026-W10", 0.05)["case_ids"]
    assert 0.03 <= len(chosen) / 2000 <= 0.07


def test_seed_cases_are_synthetic():
    assert all(c["notes"].count("@example.test") == 1 for c in make_cases())
