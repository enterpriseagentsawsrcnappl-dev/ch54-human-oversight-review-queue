"""Decision-drafting agent with a human-review gate, as a LangGraph workflow.

draft -> assess risk -> queue for review  (high risk, or any adverse outcome)
                     -> auto-accept       (low risk and outcome approve)
A case takes effect only when it was auto-accepted or a caseworker decided its review.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from app import tools
from app.config import Settings
from app.llm import ChatModel
from app.store import Store


@dataclass
class DraftResult:
    case_id: str
    outcome: str
    risk: int
    route: str
    status: str
    reasons: list[str]
    summary: str
    review_id: str | None = None
    trace: list[str] = field(default_factory=list)


class _State(TypedDict, total=False):
    case: dict[str, Any]
    draft: dict[str, Any]
    route: str
    review: dict[str, Any] | None
    trace: list[str]


class OversightAgent:
    def __init__(self, store: Store, model: ChatModel, settings: Settings,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._store = store
        self._model = model
        self._settings = settings
        self._clock = clock
        self._graph = self._build()

    def _build(self) -> Any:
        graph = StateGraph(_State)
        graph.add_node("draft", self._draft_node)
        graph.add_node("assess", self._assess_node)
        graph.add_node("queue", self._queue_node)
        graph.add_node("auto_accept", self._auto_node)
        graph.set_entry_point("draft")
        graph.add_edge("draft", "assess")
        graph.add_conditional_edges("assess", lambda s: s["route"], {"queue": "queue", "auto_accept": "auto_accept"})
        graph.add_edge("queue", END)
        graph.add_edge("auto_accept", END)
        return graph.compile()

    def draft(self, principal_id: str | None, case_id: str) -> DraftResult:
        tools.require_role(self._store, principal_id, {tools.ROLE_CASEWORKER})
        case = self._store.get("case", case_id)
        if case is None:
            raise tools.ToolError("not_found", "case not found")
        if case["status"] not in ("new", "returned"):
            raise tools.ToolError("conflict", f"case is {case['status']}; it cannot be drafted again")
        out = self._graph.invoke({"case": case, "trace": [f"loaded:{case_id}"]})
        tools.record_event(self._store, "case_drafted", principal_id, f"{case_id}:{out['route']}")
        stored = self._store.get("case", case_id) or case
        return DraftResult(
            case_id=case_id, outcome=out["draft"]["outcome"], risk=out["draft"]["risk"], route=out["route"],
            status=stored["status"], reasons=out["draft"]["reasons"], summary=out["draft"]["summary"],
            review_id=out["review"]["id"] if out.get("review") else None, trace=out["trace"],
        )

    def _draft_node(self, state: _State) -> dict[str, Any]:
        draft = tools.draft_decision(state["case"])
        draft["summary"] = tools.mask_pii(self._model.summarise(state["case"], draft))
        return {"draft": draft, "trace": state["trace"] + [f"drafted:{draft['outcome']}:risk={draft['risk']}"]}

    def _assess_node(self, state: _State) -> dict[str, Any]:
        draft = state["draft"]
        needs_review = draft["outcome"] != "approve" or draft["risk"] >= self._settings.risk_threshold
        route = "queue" if needs_review else "auto_accept"
        return {"route": route, "trace": state["trace"] + [f"assessed:{route}"]}

    def _queue_node(self, state: _State) -> dict[str, Any]:
        draft = state["draft"]
        review = tools.enqueue_review(self._store, state["case"], draft, self._clock())
        tools.set_case_state(self._store, state["case"]["id"], "queued_for_review", None, draft["outcome"])
        return {"review": review, "trace": state["trace"] + [f"queued:{review['id']}"]}

    def _auto_node(self, state: _State) -> dict[str, Any]:
        draft = state["draft"]
        tools.set_case_state(self._store, state["case"]["id"], "effective_auto", draft["outcome"], draft["outcome"])
        return {"review": None, "trace": state["trace"] + ["auto_accepted"]}
