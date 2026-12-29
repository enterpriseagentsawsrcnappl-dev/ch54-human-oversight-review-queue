# Agentic flow: ch54 OversightAgent

This state diagram shows the LangGraph workflow in `app/agent.py`. The graph has four nodes: `draft`, `assess`, `queue` and `auto_accept`. The `assess` node routes a draft to `queue` when its outcome is not approve or its risk is at or above the threshold. Otherwise it routes to `auto_accept`. The agent never decides a queued review; a caseworker does that through the review queue.

```mermaid
stateDiagram-v2
  [*] --> draft
  draft: draft (rules, masked summary)
  draft --> assess
  assess: assess (outcome and risk against threshold)
  assess --> queue: outcome not approve, or risk at or above threshold
  assess --> auto_accept: low risk and approve
  queue: queue (review pending, case queued_for_review)
  queue --> [*]
  auto_accept: auto_accept (case effective_auto)
  auto_accept --> [*]
```
