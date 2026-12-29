# ch54 Human Oversight Review Queue

A small public-benefits decision assistant. A LangGraph agent drafts an outcome for each synthetic
benefit case with one reason line per rule. Drafts that are high risk, or that are adverse
(deny or refer), go to a caseworker review queue and have no effect until a caseworker decides.
Low-risk approvals are auto-accepted, and a 5% oversight sample of those is drawn each ISO week.

All data is synthetic. Contact details use `example.test`.

## Architecture and flow diagrams

Full versions with notes are in [`docs/`](docs/): [architecture](docs/architecture.md), [request flow](docs/request-flow.md), [agentic flow](docs/agentic-flow.md), and [MCP and tool invocations](docs/mcp-agent-invocations.md).

```mermaid
flowchart LR
  GW["Gateway"] --> API["FastAPI routes"]
  API --> AGENT["OversightAgent (LangGraph)"]
  API --> TOOLS["Rules, review queue, sample"]
  AGENT --> TOOLS
  AGENT --> LLM["ChatModel (summary only)"]
  TOOLS --> STORE["Store (memory or PostgreSQL)"]
```

```mermaid
sequenceDiagram
  participant C as "Client"
  participant API as "FastAPI"
  participant AG as "OversightAgent"
  C->>API: POST /v1/cases/{case_id}/draft
  API->>AG: draft(principal_id, case_id)
  AG-->>API: route, outcome, reasons
  API-->>C: 200 DraftOut
```

```mermaid
stateDiagram-v2
  [*] --> draft
  draft --> assess
  assess --> queue: adverse or high risk
  assess --> auto_accept: low risk, approve
  queue --> [*]
  auto_accept --> [*]
```

```mermaid
sequenceDiagram
  participant H as "MCP host"
  participant MS as "MCP server"
  H->>MS: review.decide(principal_id, review_id, action, reason)
  MS-->>H: review decided (caseworker only, reason required)
```

## Architecture

```
POST /v1/cases/{id}/draft
   |
   v
LangGraph (app/agent.py)
   draft (rules, app/tools.py) -> summary (ChatModel) -> assess
        |-- adverse outcome or risk >= threshold -> queue  -> review (pending), case queued_for_review
        '-- otherwise                            -> auto_accept -> case effective_auto
Caseworker: POST /v1/review-queue/{id}/decision (accept | change | reject, reason required)
Oversight lead: POST /v1/oversight/samples/{ISO week} (deterministic 5% of effective_auto cases)
```

| File | Role |
|---|---|
| `app/tools.py` | Rules (`ELIG-01`, `AMT-01`, `APP-01`, `DOC-01`), PII masking, role checks, review queue, decisions, weekly sample |
| `app/agent.py` | `OversightAgent`: the LangGraph workflow with the review gate |
| `app/llm.py` | `OfflineModel` (default) and `BedrockModel` (summary only) |
| `app/store.py` | `MemoryStore` (tests) and `PostgresStore` (compose), JSONB records |
| `app/seed.py` | Synthetic staff (`CW-001` caseworker, `OL-001` oversight lead) and 40 cases |
| `app/main.py` | FastAPI routes, error envelope `{code, message}`, Swagger at `/docs` |
| `app/mcp_server.py` | FastMCP server with the same tool functions |

Roles come from the store, never from the request body. The caller's principal comes from the
`X-Principal-Id` header that the gateway sets. Unknown principals are refused (deny by default).

Rule set: ELIG-01 (income over 2500, weight 3, suggests deny), AMT-01 (amount over 1000, weight 2),
APP-01 (open appeal, weight 2), DOC-01 (missing document, weight 2, suggests refer). Risk is the
sum of the failed weights. The default threshold is 2 (`OVERSIGHT_RISK_THRESHOLD`).

## Endpoints

Swagger UI: `http://localhost:19054/docs`. OpenAPI: `/openapi.json`.

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/health/live` | none | Liveness |
| GET | `/health/ready` | none | Readiness, model and store in use |
| GET | `/v1/me` | any staff | Caller and role |
| GET | `/v1/cases` | caseworker | List cases |
| GET | `/v1/cases/{case_id}` | any staff | One case with its effective outcome |
| POST | `/v1/cases/{case_id}/draft` | caseworker | Draft outcome and reasons, then queue or auto-accept |
| GET | `/v1/review-queue` | any staff | Pending reviews, oldest first, with `age_hours` |
| POST | `/v1/review-queue/{review_id}/decision` | caseworker | Accept, change (needs `outcome`) or reject, with a reason |
| GET | `/v1/oversight/samples` | oversight lead | List weekly samples |
| POST | `/v1/oversight/samples/{week}` | oversight lead | Draw the sample for `2026-W03` style weeks (idempotent) |

Error codes: 401 `unauthenticated`, 403 `forbidden`, 404 `not_found`, 409 `conflict`, 422 `invalid`.

## MCP tools

| Tool | Arguments | Role |
|---|---|---|
| `queue.list` | `principal_id` | caseworker or oversight lead |
| `case.draft` | `principal_id`, `case_id` | caseworker |
| `review.decide` | `principal_id`, `review_id`, `action`, `reason`, `outcome?` | caseworker |
| `oversight.sample` | `principal_id`, `week` | oversight lead |

Run over stdio with `python -m app.mcp_server`.

## Run with Docker Compose

```
docker compose up --build
curl http://localhost:19054/health/live
curl -H "X-Principal-Id: CW-001" -X POST http://localhost:19054/v1/cases/CASE-0007/draft
```

Ports: API `19054`, Postgres `25054` (pgvector image, local demo password only).

## Tests

```
pip install -e ".[test]"   # or use a virtualenv with the pinned versions
pytest -q tests/unit --cov=app --cov-report=term
```

Measured: **49 tests passed**, total line coverage **94%** of `app/`. The PostgresStore class and
the Bedrock adapter are excluded with `# pragma: no cover`; PostgresStore is exercised by the
compose check below.

Test names state the criteria they check: `test_high_risk_draft_is_queued_and_has_no_effect_until_reviewed`
(no high-risk decision takes effect without review), `test_reasons_block_cites_a_rule_for_every_line`
(every reason cites a rule), `test_oversight_sample_is_drawn_for_the_week_and_is_idempotent`
(weekly sample), `test_queue_shows_age_of_each_pending_item` (age shown). Safety rules have their
own tests: PII masking, deny by default, decision needs a reason, change needs an outcome, a
decided review cannot be decided twice, and a rejected case has no effect.

Verified in Docker Compose (this project): `GET /health/live` returned `{"status":"ok"}` (200);
`GET /v1/me` as `CW-001` returned the caseworker record (200); `POST /v1/cases/CASE-0001/draft`
returned `approve`, risk 0, `auto_accept` (200); `GET /v1/review-queue` returned `[]` (200);
`/openapi.json` listed 10 paths.

## Not exercised

- AWS services named for this project are not called by any test or by the default configuration: Step
  Functions (task token), Amazon SQS, Amazon Augmented AI, Amazon DynamoDB, CloudWatch. The
  review queue is stored in the local record store (Postgres or memory) instead.
- Amazon Bedrock (`BedrockModel`) is implemented but needs AWS credentials; it only writes the
  summary text. The rules decide outcomes.
- Acceptance criteria that need the AWS account or a live oversight cycle: the weekly sample
  running unattended on a schedule (only the draw itself is tested), and the 5% rate over real
  traffic (tested on synthetic data only).
- No load testing. No infrastructure as code. No production readiness is claimed from these tests.
