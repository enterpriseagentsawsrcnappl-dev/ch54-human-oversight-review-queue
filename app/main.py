"""HTTP API for the human oversight review queue. Swagger UI at /docs, OpenAPI at /openapi.json.

The caller identifies itself with X-Principal-Id (set by the gateway). Roles come from the store,
never from the request body. Errors use the envelope {"code", "message"}.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import mcp_server
from app import tools
from app.agent import OversightAgent
from app.config import Settings, get_settings
from app.llm import build_model
from app.seed import seed
from app.store import Store, build_store
from app.tools import ToolError

app = FastAPI(
    title="Human Oversight Review Queue (ch54)",
    version="0.1.0",
    description="Drafts benefit decisions with rule-cited reasons, sends high-risk drafts to a caseworker, "
                "and draws a weekly oversight sample of auto-accepted drafts. Synthetic data only. "
                "PRD: PRD-CH54-HUMAN-OVERSIGHT-REVIEW-QUEUE.",
)

STATUS_FOR_CODE = {"unauthenticated": 401, "forbidden": 403, "not_found": 404, "conflict": 409, "invalid": 422}


class ErrorOut(BaseModel):
    code: str
    message: str


class StaffOut(BaseModel):
    id: str
    name: str
    role: str


class CaseOut(BaseModel):
    id: str
    applicant: str
    household_income: float
    amount: float
    open_appeal: bool
    documents_complete: bool
    status: str
    effective_outcome: str | None = None
    draft_outcome: str | None = None


class DraftOut(BaseModel):
    case_id: str
    outcome: str = Field(description="Proposed outcome: approve, deny or refer.")
    risk: int = Field(description="Sum of the weights of the failed rules.")
    route: str = Field(description="queue (human review) or auto_accept.")
    status: str = Field(description="queued_for_review or effective_auto.")
    reasons: list[str] = Field(description="One line per rule, each starting with its rule ID.")
    summary: str
    review_id: str | None = None
    trace: list[str] = Field(description="Steps the agent took (no personal data).")


class ReviewOut(BaseModel):
    id: str
    case_id: str
    status: str
    outcome: str
    final_outcome: str | None = None
    risk: int
    reasons: list[str]
    created_at: str
    decided_at: str | None = None
    reviewer: str | None = None
    reason: str | None = None
    age_hours: float | None = Field(default=None, description="Hours since the draft was queued (pending items).")


class DecisionIn(BaseModel):
    action: str = Field(pattern="^(accept|change|reject)$", description="accept, change or reject the draft.")
    reason: str = Field(min_length=1, max_length=500, description="Why the caseworker decided this.")
    outcome: str | None = Field(default=None, pattern="^(approve|deny|refer)$",
                                description="Required for change: the outcome to record.")


class SampleOut(BaseModel):
    id: str
    week: str
    case_ids: list[str]
    candidates: int
    fraction: float
    drawn_by: str
    drawn_at: str


_state: dict[str, Any] = {}


def get_store() -> Store:
    return _state["store"]


def get_agent() -> OversightAgent:
    return _state["agent"]


def get_principal(request: Request) -> str:
    principal = request.headers.get("X-Principal-Id")
    if not principal:
        raise ToolError("unauthenticated", "X-Principal-Id header is required")
    return principal


@app.on_event("startup")
def startup() -> None:
    settings: Settings = get_settings()
    store = build_store(settings.database_url)
    seed(store)
    _state["store"] = store
    _state["agent"] = OversightAgent(store, build_model(settings), settings)
    mcp_server.bind(store, _state["agent"])


@app.exception_handler(ToolError)
async def tool_error(request: Request, exc: ToolError) -> JSONResponse:
    return JSONResponse(status_code=STATUS_FOR_CODE.get(exc.code, 400), content={"code": exc.code, "message": exc.message})


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    first = exc.errors()[0]
    where = ".".join(str(part) for part in first.get("loc", []))
    return JSONResponse(status_code=422, content={"code": "invalid", "message": f"{where}: {first.get('msg')}"})


@app.get("/health/live", tags=["health"], summary="Liveness probe")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"], summary="Readiness probe")
def ready() -> dict[str, Any]:
    settings = get_settings()
    return {"status": "ok", "model": settings.model_provider, "store": "postgres" if settings.database_url else "memory"}


@app.get("/v1/me", response_model=StaffOut, tags=["identity"], summary="Who the caller is and its role",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}})
def me(principal: str = Depends(get_principal), store: Store = Depends(get_store)) -> StaffOut:
    return StaffOut(**tools.require_role(store, principal, tools.ALL_ROLES))


@app.get("/v1/cases", response_model=list[CaseOut], tags=["cases"], summary="List synthetic benefit cases (caseworker)",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}})
def list_cases(principal: str = Depends(get_principal), store: Store = Depends(get_store)) -> list[CaseOut]:
    return [CaseOut(**c) for c in tools.list_cases(store, principal)]


@app.get("/v1/cases/{case_id}", response_model=CaseOut, tags=["cases"], summary="Get one case (any staff role)",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 404: {"model": ErrorOut}})
def get_case(case_id: str, principal: str = Depends(get_principal), store: Store = Depends(get_store)) -> CaseOut:
    return CaseOut(**tools.get_case(store, principal, case_id))


@app.post("/v1/cases/{case_id}/draft", response_model=DraftOut, tags=["cases"],
          summary="Draft an outcome with reasons; high-risk drafts go to the review queue",
          responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 404: {"model": ErrorOut}, 409: {"model": ErrorOut}})
def draft_case(case_id: str, principal: str = Depends(get_principal)) -> DraftOut:
    result = get_agent().draft(principal, case_id)
    return DraftOut(**result.__dict__)


@app.get("/v1/review-queue", response_model=list[ReviewOut], tags=["review-queue"],
         summary="Pending reviews, oldest first, with the age of each item",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}})
def review_queue(principal: str = Depends(get_principal), store: Store = Depends(get_store)) -> list[ReviewOut]:
    return [ReviewOut(**r) for r in tools.list_queue(store, principal, datetime.now(UTC))]


@app.post("/v1/review-queue/{review_id}/decision", response_model=ReviewOut, tags=["review-queue"],
          summary="Caseworker accepts, changes or rejects a queued draft",
          responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 404: {"model": ErrorOut},
                     409: {"model": ErrorOut}, 422: {"model": ErrorOut}})
def decide(review_id: str, body: DecisionIn, principal: str = Depends(get_principal),
           store: Store = Depends(get_store)) -> ReviewOut:
    review = tools.decide_review(store, principal, review_id, body.action, body.reason, body.outcome, datetime.now(UTC))
    return ReviewOut(**review)


@app.get("/v1/oversight/samples", response_model=list[SampleOut], tags=["oversight"],
         summary="Weekly oversight samples (oversight lead)",
         responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}})
def list_samples(principal: str = Depends(get_principal), store: Store = Depends(get_store)) -> list[SampleOut]:
    return [SampleOut(**s) for s in tools.list_samples(store, principal)]


@app.post("/v1/oversight/samples/{week}", response_model=SampleOut, tags=["oversight"],
          summary="Draw the sample of auto-accepted drafts for an ISO week (idempotent)",
          responses={401: {"model": ErrorOut}, 403: {"model": ErrorOut}, 422: {"model": ErrorOut}})
def draw_sample(week: str, principal: str = Depends(get_principal), store: Store = Depends(get_store)) -> SampleOut:
    record = tools.draw_oversight_sample(store, principal, week, get_settings().oversight_fraction, datetime.now(UTC))
    return SampleOut(**record)
