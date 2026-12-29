import asyncio
from datetime import UTC, datetime

from app import mcp_server
from app.agent import OversightAgent
from app.config import Settings
from app.llm import OfflineModel
from app.seed import seed
from app.store import MemoryStore
from tests.unit.conftest import CASEWORKER, OVERSIGHT


def _tool_names():
    return {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}


def _bind():
    store = MemoryStore()
    seed(store)
    agent = OversightAgent(store, OfflineModel(), Settings())
    mcp_server.bind(store, agent)
    return store


def test_mcp_server_exposes_the_four_oversight_tools():
    assert _tool_names() == {"queue.list", "case.draft", "review.decide", "oversight.sample"}


def test_mcp_draft_tool_uses_the_bound_agent():
    _bind()
    result = asyncio.run(mcp_server.mcp.call_tool("case.draft", {"principal_id": CASEWORKER, "case_id": "CASE-0002"}))
    assert "CASE-0002" in str(result)


def test_mcp_oversight_tool_enforces_the_role():
    _bind()
    try:
        asyncio.run(mcp_server.mcp.call_tool("oversight.sample", {"principal_id": CASEWORKER, "week": "2026-W01"}))
        raise AssertionError("expected a refusal")
    except Exception as exc:  # FastMCP wraps tool errors
        assert "not allowed" in str(exc)


def test_mcp_queue_tool_lists_for_oversight_lead():
    _bind()
    result = asyncio.run(mcp_server.mcp.call_tool("queue.list", {"principal_id": OVERSIGHT}))
    assert result is not None and datetime.now(UTC).year >= 2026
