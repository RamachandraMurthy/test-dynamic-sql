# Chat-to-Data Architecture Document

This document outlines the Proof of Concept (POC) architecture for the Chat-to-Data application, focusing on the integration of the Model Context Protocol (MCP) and **Dynamic SQL Generation**.

---

## 🎯 Core Objective
The primary goal of this POC is to demonstrate that an LLM can interact with a structured database through an MCP server using **zero hardcoded SQL queries**. All SQL for business logic is generated dynamically based on natural language prompts and the provided database schema.

---

## 🌐 System Context
Shows the system's relationship with external users and API providers.

<div align="center">
  <img src="docs/images/context_diagram.png" width="500" alt="System Context Diagram" style="border-radius: 8px; border: 1px solid #ddd;">
</div>

<details>
<summary>View Mermaid Source</summary>

```mermaid
graph LR
    User([Business User]) -- "Natural Language" --> App[Chat-to-Data App]
    App -- "Prompts & Context" --> Gemini((Gemini API))
    Gemini -- "SQL & Tool Calls" --> App
    App -- "Queries" --> SQLite[(SQLite DB)]
```
</details>

---

## 🏗️ Technical Architecture
Detailed view of the internal components and the **MCP boundary**.

<div align="center">
  <img src="docs/images/system_diagram.png" width="700" alt="System Architecture Diagram" style="border-radius: 8px; border: 1px solid #ddd;">
</div>

<details>
<summary>View Mermaid Source</summary>

```mermaid
graph TD
    User([User]) --> Frontend[Frontend UI - Vanilla JS]
    Frontend --> BackendClient[FastAPI Backend - MCP Client]
    
    subgraph "Orchestration Layer"
        BackendClient --> GeminiOrch[Gemini - Orchestrator]
        GeminiOrch -- "Tool call (HTTP MCP)" --> MCPServer[FastMCP Server — /mcp]
    end
    
    subgraph "MCP Server - Data Access Layer"
        MCPServer -- "question (NL)" --> SQLGen[LLM SQL Generator]
        SQLGen -- "Dynamic SQL" --> DBExec[SQLite Executor]
        DBExec --> Database[(SQLite Database)]
    end
    
    Database --> DBExec
    DBExec -- "Query Results" --> MCPServer
    MCPServer -- "Protocol Response" --> BackendClient
    BackendClient --> GeminiOrch
    GeminiOrch -- "Natural Language Answer" --> Frontend
```
</details>

---

## 📊 Data Model
The internal schema that the LLM uses to synthesize dynamic SQL queries.

<div align="center">
  <img src="docs/images/er_diagram.png" width="450" alt="Database ER Diagram" style="border-radius: 8px; border: 1px solid #ddd;">
</div>

<details>
<summary>View Mermaid Source</summary>

```mermaid
erDiagram
    DEPARTMENTS ||--o{ EMPLOYEES : "has"
    EMPLOYEES ||--o| DEPARTMENTS : "manages"

    EMPLOYEES {
        int id PK
        string name
        string department
        string role
        int salary
        string location
        int department_id FK
    }

    DEPARTMENTS {
        int id PK
        string name
        int budget
        int manager_id FK
        string location
    }
```
</details>

---

### Independent Multi-Server Registry
The system is designed to treat MCP servers as modular, independent units.
- **Transport**: The reference server uses **FastMCP 3.x streamable HTTP** (not SSE). It listens on port **8001** with MCP path **`/mcp`** (full base URL `http://127.0.0.1:8001/mcp`).
- **Registry**: The `MCP_SERVER_REGISTRY` in `main.py` is a list of those MCP base URLs (local or remote).
- **Aggregated Discovery**: On startup, the client connects to *every* server in the registry, calls `list_tools()`, and merges declarations into one Gemini `Tool` object.
- **Dynamic Routing**: `TOOL_TO_SERVER_MAP` records which server registered each tool name. When Gemini requests a call, the backend opens a FastMCP `Client` to the correct URL.
- **Model instructions**: Discovered tool names are appended to the chat model's system instruction so the model is steered toward real tool names only (still with Gemini function-calling mode `AUTO` so plain-text replies remain possible).
- **Multi-round tool loop**: A single `POST /mcp-chat` may perform several **send_message → tool call(s) → function_response** cycles (capped by `MAX_MCP_TOOL_ROUNDS` in `main.py`, currently 8) until the model returns user-visible text. If the model emits **multiple** `function_call` parts in one turn, each is executed and returned in one batched `function_response`.
- **Horizontal Scaling**: Add specialized servers by appending another MCP base URL to the registry (watch for **tool name collisions** across servers—the map is keyed by name).

---

### MCP tool surface (reference server)
Tools are implemented in `backend/mcp_server.py` with **Pydantic** return types so JSON Schema (and thus Gemini tool metadata) includes structured output fields. Tools are annotated as read-only hints for clients that honor MCP tool annotations.

| Tool | Role |
| :--- | :--- |
| `query_database` | Natural-language question → `generate_sql` → read-only `execute_read_query` |
| `get_database_schema` | Returns table/column metadata from SQLite |
| `get_table_raw_data` | Reads a whole table by name (after existence check) |

## 🔄 Dynamic SQL Flow
The system generates required SQL on-the-fly, mapping natural language to the schema without any pre-defined query strings.

### Execution Sequence

<div align="center">
  <img src="docs/images/sequence_diagram_refined.png" width="800" alt="Query Processing Flow Sequence Diagram" style="border-radius: 8px; border: 1px solid #ddd;">
</div>

<details>
<summary>View Mermaid Source</summary>

```mermaid
sequenceDiagram
    U->>F: "Show me the manager of Engineering"
    F->>B: POST /mcp-chat
    Note over B,G: PHASE 1: DECISION (may repeat after each tool result; bounded rounds)
    B->>G: User Prompt + Tool Definitions (discovered names + usage hints)
    G->>G: Analysis: Intent requires database access
    G-->>B: DECISION: Call tool "query_database(question=...)"
    
    Note over B,D: PHASE 2: EXECUTION (Inside MCP Boundary; HTTP to /mcp)
    B->>S: MCP.call_tool("query_database", args)
    S->>L: generate_sql("Who is the manager...")
    L-->>S: "SELECT e.name FROM employees..."
    S->>D: Execute Dynamic SQL
    D-->>S: Raw Data: {"name": "Alice"}
    S-->>B: JSON tool result (typed contract from Pydantic output model)
    
    Note over B,G: PHASE 3: SYNTHESIS (loop until text reply)
    B->>G: function_response (batched if multiple tools were called)
    G-->>B: Final Answer: "The manager... is Alice." (or another tool call)
    B->>F: Response to UI (`direct` or `mcp_tool`, plus optional tool metadata)
    F->>U: Display Answer (lite markdown rendering)
```
</details>

---

## 🧩 Key Components

| Component | Responsibility | Technology |
| :--- | :--- | :--- |
| **Frontend** | Interactive UI, table/schema views, MCP chat with lite markdown rendering. | HTML, CSS, Vanilla JS |
| **MCP Client** | FastAPI app: aggregated tool discovery over HTTP MCP URLs, session chat, multi-round function calling, `TOOL_TO_SERVER_MAP` routing. | Python, FastAPI, `fastmcp` client, `google-generativeai` |
| **MCP Server** | Publishes DB tools over streamable HTTP (`/mcp`); executes `generate_sql` + read queries inside the MCP boundary. | Python, FastMCP 3.x, Pydantic tool outputs |
| **SQL Generator** | Natural language → SQLite `SELECT` using schema in system prompt (`llm_service.py`). | Gemini (`gemini-flash-latest`) |
| **Database** | Employee/department records; init + seed on FastAPI startup. | SQLite (`backend/chat_data.db`) |

---

## 🛡️ Security & Constraints
- **Read-Only**: SQL generation is restricted to `SELECT` operations only (keyword check in `execute_read_query`).
- **Protocol Isolation**: LLM access to rows is through MCP tools; the direct `/query` path still uses the same generator + executor but bypasses MCP.
- **Query Sanitization**: Backend validation blocks destructive SQL keywords (`INSERT`, `UPDATE`, `DELETE`, etc.).
- **Tool hints**: Reference MCP tools declare read-only / closed-world annotations for spec-compliant clients (defense-in-depth with server-side checks above).
