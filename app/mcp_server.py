"""MCP server exposing the oversight tools (Model Context Protocol, official Python SDK / FastMCP).

Run over stdio for an MCP client:  python -m app.mcp_server
Each tool takes `principal_id`, which the host verifies; the tool checks the role before acting.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from mcp.server.fastmcp import FastMCP

from app import tools
from app.agent import OversightAgent
from app.config import get_settings
from app.llm import build_model
from app.seed import seed
from app.store import Store, build_store

mcp = FastMCP("human-oversight-review-queue")
_store: Store | None = None
_agent: OversightAgent | None = None


def bind(store: Store, agent: OversightAgent) -> None:
    global _store, _agent
    _store, _agent = store, agent


def _s() -> Store:
    global _store, _agent
    if _store is None:
        settings = get_settings()
        store = build_store(settings.database_url)
        seed(store)
        bind(store, OversightAgent(store, build_model(settings), settings))
    assert _store is not None
    return _store


def _a() -> OversightAgent:
    _s()
    assert _agent is not None
    return _agent


@mcp.tool(name="queue.list")
def queue_list(principal_id: str) -> list[dict[str, Any]]:
    """Pending reviews with their age in hours. Caseworker or oversight lead only."""
    return tools.list_queue(_s(), principal_id, datetime.now(UTC))


@mcp.tool(name="case.draft")
def case_draft(principal_id: str, case_id: str) -> dict[str, Any]:
    """Draft an outcome with rule-cited reasons. High-risk drafts are queued for a caseworker."""
    return asdict(_a().draft(principal_id, case_id))


@mcp.tool(name="review.decide")
def review_decide(principal_id: str, review_id: str, action: str, reason: str, outcome: str | None = None) -> dict[str, Any]:
    """Accept, change or reject a queued draft. A reason is required. Caseworker only."""
    return tools.decide_review(_s(), principal_id, review_id, action, reason, outcome, datetime.now(UTC))


@mcp.tool(name="oversight.sample")
def oversight_sample(principal_id: str, week: str) -> dict[str, Any]:
    """Draw the oversight sample for an ISO week (for example 2026-W03). Oversight lead only."""
    return tools.draw_oversight_sample(_s(), principal_id, week, get_settings().oversight_fraction, datetime.now(UTC))


if __name__ == "__main__":
    mcp.run()
