from app.agent import OversightAgent
from app.config import Settings
from app.llm import OfflineModel
from app.store import MemoryStore
from app.tools import ToolError
from tests.unit.conftest import CASEWORKER, OVERSIGHT, make_case


def test_high_risk_draft_is_queued_and_has_no_effect_until_reviewed(agent, store):
    # Acceptance: no high-risk decision takes effect without a review.
    store.put("case", make_case(id="CASE-A1", household_income=3000.0))
    result = agent.draft(CASEWORKER, "CASE-A1")
    assert result.route == "queue" and result.status == "queued_for_review" and result.review_id
    assert store.get("case", "CASE-A1")["effective_outcome"] is None


def test_adverse_outcome_is_queued_even_when_risk_is_below_threshold(store):
    agent = OversightAgent(store, OfflineModel(), Settings(risk_threshold=99))
    store.put("case", make_case(id="CASE-A2", household_income=3000.0))
    assert agent.draft(CASEWORKER, "CASE-A2").route == "queue"


def test_clean_low_risk_case_is_auto_accepted_and_effective(agent, store):
    store.put("case", make_case(id="CASE-A3"))
    result = agent.draft(CASEWORKER, "CASE-A3")
    assert result.route == "auto_accept" and result.status == "effective_auto" and result.review_id is None
    assert store.get("case", "CASE-A3")["effective_outcome"] == "approve"


def test_reasons_block_cites_a_rule_for_every_line(agent, store):
    # Acceptance: every reasons block cites a rule.
    store.put("case", make_case(id="CASE-A4", amount=1400.0))
    result = agent.draft(CASEWORKER, "CASE-A4")
    assert result.reasons and all(line.startswith("[") and "]" in line for line in result.reasons)


def test_caseworker_decision_makes_a_queued_case_effective(agent, store):
    from app import tools
    store.put("case", make_case(id="CASE-A5", documents_complete=False))
    review_id = agent.draft(CASEWORKER, "CASE-A5").review_id
    tools.decide_review(store, CASEWORKER, review_id, "accept", "documents received by phone")
    case = store.get("case", "CASE-A5")
    assert case["status"] == "effective_reviewed" and case["effective_outcome"] == "refer"


def test_redrafting_a_queued_case_is_refused(agent, store):
    store.put("case", make_case(id="CASE-A6", documents_complete=False))
    agent.draft(CASEWORKER, "CASE-A6")
    try:
        agent.draft(CASEWORKER, "CASE-A6")
        raise AssertionError("expected conflict")
    except ToolError as err:
        assert err.code == "conflict"


def test_unknown_principal_is_refused_before_the_workflow_runs(agent, store):
    store.put("case", make_case(id="CASE-A7"))
    try:
        agent.draft("NOBODY", "CASE-A7")
        raise AssertionError("expected forbidden")
    except ToolError as err:
        assert err.code == "forbidden"
    assert store.get("case", "CASE-A7")["status"] == "new"


def test_unknown_case_is_not_found(agent):
    try:
        agent.draft(CASEWORKER, "CASE-NONE")
        raise AssertionError("expected not_found")
    except ToolError as err:
        assert err.code == "not_found"


def test_summary_from_the_model_is_masked(store, settings):
    class LeakyModel(OfflineModel):
        def summarise(self, case, draft):
            return "Contact a.b@example.test about this case."

    agent = OversightAgent(store, LeakyModel(), settings)
    store.put("case", make_case(id="CASE-A8"))
    assert "example.test" not in agent.draft(CASEWORKER, "CASE-A8").summary


def test_trace_records_each_workflow_step(agent, store):
    store.put("case", make_case(id="CASE-A9", amount=1400.0))
    trace = agent.draft(CASEWORKER, "CASE-A9").trace
    assert trace[0].startswith("loaded:") and any(s.startswith("drafted:") for s in trace)
    assert trace[-1].startswith("queued:") or trace[-1] == "auto_accepted"


def test_oversight_lead_cannot_draft(agent, store):
    store.put("case", make_case(id="CASE-B1"))
    try:
        agent.draft(OVERSIGHT, "CASE-B1")
        raise AssertionError("expected forbidden")
    except ToolError as err:
        assert err.code == "forbidden"
