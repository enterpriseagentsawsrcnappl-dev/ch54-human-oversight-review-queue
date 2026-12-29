# MCP and tool invocations: ch54

This sequence shows how an MCP host calls the tools in `app/mcp_server.py`. Each tool takes `principal_id` and checks the role in `app/tools.py` before acting. `case.draft` runs the agent. `review.decide` is the human gate: only a caseworker can accept, change or reject a queued draft, and a reason is required. `oversight.sample` is limited to the oversight lead.

```mermaid
sequenceDiagram
  participant H as "MCP host"
  participant MS as "app/mcp_server.py"
  participant AG as "app/agent.py OversightAgent"
  participant T as "app/tools.py"
  H->>MS: case.draft(principal_id, case_id)
  MS->>AG: draft(principal_id, case_id)
  AG->>T: require_role(caseworker)
  AG-->>MS: DraftResult (route, outcome, reasons)
  MS-->>H: draft, queued or auto_accept
  H->>MS: review.decide(principal_id, review_id, action, reason, outcome)
  MS->>T: decide_review (caseworker, reason required)
  alt reject
    T-->>MS: case returned, no effect
  else accept or change
    T-->>MS: case effective_reviewed with final outcome
  end
  MS-->>H: review record
  H->>MS: oversight.sample(principal_id, week)
  MS->>T: draw_oversight_sample (oversight_lead only)
  MS-->>H: sample for the ISO week
```
