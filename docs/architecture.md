# Architecture: ch54 Human Oversight Review Queue

This diagram shows the decision assistant's components. The FastAPI routes and the MCP server both call the same tools in `app/tools.py`, which hold the rules, the review queue and the weekly sample. The LangGraph `OversightAgent` drafts each outcome and sends risky drafts to the queue. The chat model defaults to an offline stand-in and calls Amazon Bedrock only for the summary text, never for the outcome.

```mermaid
flowchart LR
  GW["Gateway (principal header)"] --> API["app/main.py FastAPI routes"]
  MCPH["MCP host"] --> MCP["app/mcp_server.py FastMCP tools"]
  API --> AGENT["app/agent.py OversightAgent (LangGraph)"]
  MCP --> AGENT
  API --> TOOLS["app/tools.py rules, queue, decisions, sample"]
  MCP --> TOOLS
  AGENT --> TOOLS
  AGENT --> LLM["app/llm.py ChatModel (summary only)"]
  LLM --> OFF["OfflineModel (default stand-in)"]
  LLM --> BED["BedrockModel (Amazon Bedrock, optional)"]
  TOOLS --> STORE["app/store.py Store"]
  AGENT --> STORE
  STORE --> MEM["MemoryStore (tests and demo)"]
  STORE --> PG["PostgreSQL (compose)"]
```
