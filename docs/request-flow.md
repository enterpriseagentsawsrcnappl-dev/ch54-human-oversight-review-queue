# Request flow: ch54 draft a case

This sequence follows one call to `POST /v1/cases/{case_id}/draft` through the caseworker role check, the LangGraph draft, the review gate and the store. A risky or adverse draft is queued and has no effect until a caseworker decides. A low-risk approval takes effect at once and is marked `effective_auto`.

```mermaid
sequenceDiagram
  participant C as "Client"
  participant API as "app/main.py"
  participant AG as "app/agent.py OversightAgent"
  participant T as "app/tools.py"
  participant M as "app/llm.py ChatModel"
  participant S as "app/store.py Store"
  C->>API: POST /v1/cases/{case_id}/draft (principal)
  API->>AG: draft(principal_id, case_id)
  AG->>T: require_role(caseworker)
  alt unknown principal or wrong role
    API-->>C: 401 or 403 {code, message}
  else caseworker
    AG->>S: get case (status new or returned)
    AG->>T: draft_decision(case) (rules, reasons)
    AG->>M: summarise(case, draft), then mask_pii
    alt outcome not approve, or risk at or above threshold
      AG->>T: enqueue_review, set case queued_for_review
      AG->>S: put review (pending)
    else low risk approve
      AG->>T: set case effective_auto
    end
    AG->>T: record_event(case_drafted)
    AG-->>API: DraftResult (route, status, reasons, summary)
    API-->>C: 200 DraftOut
  end
```
