import pytest

from app.agent import OversightAgent
from app.config import Settings
from app.llm import OfflineModel
from app.seed import seed
from app.store import MemoryStore

CASEWORKER = "CW-001"
OVERSIGHT = "OL-001"


def make_case(**overrides):
    case = {
        "id": "CASE-T001", "applicant": "Test Applicant", "household_income": 1500.0, "amount": 400.0,
        "open_appeal": False, "documents_complete": True, "notes": "", "status": "new",
        "effective_outcome": None, "draft_outcome": None,
    }
    case.update(overrides)
    return case


@pytest.fixture
def store():
    s = MemoryStore()
    seed(s)
    return s


@pytest.fixture
def settings():
    return Settings(model_provider="offline", risk_threshold=2, oversight_fraction=0.05)


@pytest.fixture
def agent(store, settings):
    return OversightAgent(store, OfflineModel(), settings)
