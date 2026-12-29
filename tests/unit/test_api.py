import pytest
from fastapi.testclient import TestClient

from app import main
from app.agent import OversightAgent
from app.config import Settings
from app.llm import OfflineModel
from app.seed import seed
from app.store import MemoryStore
from tests.unit.conftest import CASEWORKER, OVERSIGHT

CW = {"X-Principal-Id": CASEWORKER}
OL = {"X-Principal-Id": OVERSIGHT}


@pytest.fixture
def client():
    store = MemoryStore()
    seed(store)
    settings = Settings(model_provider="offline")
    main._state["store"] = store
    main._state["agent"] = OversightAgent(store, OfflineModel(), settings)
    return TestClient(main.app)


def test_health(client):
    assert client.get("/health/live").json() == {"status": "ok"}
    assert client.get("/health/ready").json()["store"] == "memory"


def test_missing_principal_header_is_unauthenticated_envelope(client):
    r = client.get("/v1/cases")
    assert r.status_code == 401 and r.json()["code"] == "unauthenticated"


def test_unknown_principal_is_forbidden(client):
    r = client.get("/v1/cases", headers={"X-Principal-Id": "NOBODY"})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"


def test_validation_error_uses_error_envelope(client):
    r = client.post("/v1/review-queue/REV-1/decision", json={"action": "delete", "reason": "x"}, headers=CW)
    assert r.status_code == 422 and r.json()["code"] == "invalid"


def test_me_returns_role(client):
    assert client.get("/v1/me", headers=OL).json()["role"] == "oversight_lead"


def test_draft_endpoint_returns_rule_cited_reasons(client):
    r = client.post("/v1/cases/CASE-0001/draft", headers=CW)
    body = r.json()
    assert r.status_code == 200 and body["case_id"] == "CASE-0001" and body["reasons"]
    assert body["route"] in ("queue", "auto_accept")


def test_draft_unknown_case_is_404(client):
    r = client.post("/v1/cases/CASE-NONE/draft", headers=CW)
    assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_queue_lists_pending_items_with_age(client):
    drafts = [client.post(f"/v1/cases/CASE-{i:04d}/draft", headers=CW).json() for i in (1, 2, 3, 4, 5, 7)]
    queued = [d for d in drafts if d["route"] == "queue"]
    assert queued, "seed data should include at least one case that needs review"
    items = client.get("/v1/review-queue", headers=CW).json()
    assert all(item["age_hours"] is not None and item["status"] == "pending" for item in items)


def test_decision_endpoint_accepts_then_conflicts(client):
    queued = next(d for d in (client.post(f"/v1/cases/CASE-{i:04d}/draft", headers=CW).json() for i in range(1, 41))
                  if d["route"] == "queue")
    body = {"action": "accept", "reason": "checked the file"}
    first = client.post(f"/v1/review-queue/{queued['review_id']}/decision", json=body, headers=CW)
    assert first.status_code == 200 and first.json()["status"] == "accepted"
    second = client.post(f"/v1/review-queue/{queued['review_id']}/decision", json=body, headers=CW)
    assert second.status_code == 409


def test_change_without_outcome_is_rejected(client):
    r = client.post("/v1/review-queue/REV-x/decision", json={"action": "change", "reason": "x"}, headers=CW)
    assert r.status_code == 422


def test_oversight_sample_endpoints(client):
    assert client.get("/v1/oversight/samples", headers=CW).status_code == 403
    r = client.post("/v1/oversight/samples/2026-W05", headers=OL)
    assert r.status_code == 200 and r.json()["week"] == "2026-W05"
    assert client.post("/v1/oversight/samples/May", headers=OL).status_code == 422
    assert [s["week"] for s in client.get("/v1/oversight/samples", headers=OL).json()] == ["2026-W05"]


def test_cases_list_is_caseworker_only(client):
    assert client.get("/v1/cases", headers=CW).status_code == 200
    assert client.get("/v1/cases", headers=OL).status_code == 403


def test_openapi_documents_every_route_with_summary_and_tags(client):
    spec = client.get("/openapi.json").json()
    for path in ("/v1/me", "/v1/cases", "/v1/cases/{case_id}", "/v1/cases/{case_id}/draft", "/v1/review-queue",
                 "/v1/review-queue/{review_id}/decision", "/v1/oversight/samples", "/v1/oversight/samples/{week}"):
        operation = next(iter(spec["paths"][path].values()))
        assert operation["summary"] and operation["tags"]
    assert client.get("/docs").status_code == 200
