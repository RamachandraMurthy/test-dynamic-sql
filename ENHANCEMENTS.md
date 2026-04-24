# MCP Enhancements — Learning Path

A practice-ordered backlog for evolving this POC. The first section (**Learning Path**) is
the curriculum: do these in order, they build on each other, and each teaches one core
MCP concept. The second section (**Backlog**) lists everything else worth knowing — pull
items up into the Learning Path as the project matures.

**Reference points (verified April 2026):**
- Latest MCP spec revision: **2025-11-25** (one-year anniversary release)
- Active roadmap: **2026 MCP Roadmap** (Tasks primitive, stateless Streamable HTTP, enterprise features)
- Library: **FastMCP 3.2.4** (April 14, 2026) — major rewrite vs 2.x with composable Providers/Transforms

**Current state of this codebase (what we'll be changing):**
- `backend/mcp_server.py` exposes 3 tools (`query_database`, `get_database_schema`, `get_table_raw_data`) over **SSE** transport on port 8001
- `backend/main.py` runs a FastAPI app with one MCP server registered at `http://127.0.0.1:8001/sse`
- `requirements.txt` pins nothing — likely on FastMCP 2.x
- No resources, no prompts, no annotations, no output schemas, no tasks
- One MCP server in the registry, so the "multi-server" architecture is theoretical

---

# Learning Path — do these in order

Each step has: **What you learn**, **Files to change** (with line numbers), **How** (code), **Verify** (how to confirm it works).

---

## Step 1. Bring the stack to today's baseline (Streamable HTTP + FastMCP 3.x)

**What you learn:** the difference between SSE (legacy) and Streamable HTTP (current); FastMCP's transport API; how MCP libraries evolve.

**Files to change:**
- `requirements.txt`
- `backend/mcp_server.py:138`
- `backend/main.py:121`

**How:**

1. Pin FastMCP 3.x in `requirements.txt`:
   ```
   fastmcp>=3.2,<4
   ```
   Then `pip install -U -r requirements.txt`.

2. In `backend/mcp_server.py:138`, change the run call:
   ```python
   # before
   mcp.run(transport="sse", host="127.0.0.1", port=8001)
   # after
   mcp.run(transport="http", host="127.0.0.1", port=8001, path="/mcp")
   ```

3. In `backend/main.py:121`, update the registry URL:
   ```python
   MCP_SERVER_REGISTRY = [
       "http://127.0.0.1:8001/mcp",
   ]
   ```

**Verify:** restart the server (`./stop_server.ps1` then `./start_server.ps1`). Open MCP Chat and ask "show me employees". The flow should still work end-to-end. Watch for `transport=http` in the FastMCP startup log.

---

## Step 2. Get MCP Inspector running (your debugging eyes)

**What you learn:** how to introspect any MCP server without writing code; the standard MCP debugging workflow you'll use for every step below.

**Files to change:** none.

**How:**

```bash
npx @modelcontextprotocol/inspector http://127.0.0.1:8001/mcp
```

Open the URL it prints. In the Inspector UI:
- Click **List Tools** — see your 3 tools.
- Click `query_database`, fill in `question: "Who earns more than 100k?"`, hit **Run**. You'll see the raw JSON-RPC request and response.

**Verify:** every tool call shows up with full request/response visible. From now on, when something acts weird, check Inspector before guessing.

---

## Step 3. Add metadata: server description, tool annotations, output schemas

**What you learn:** MCP is metadata-driven — clients and LLMs reason about tools using the metadata, not the code. This is also how spec 2025-11-25's `Implementation.description` and `readOnlyHint` annotations work.

**Files to change:** `backend/mcp_server.py`

**How:**

1. Top of `backend/mcp_server.py`, add a Pydantic model for output (FastMCP 3.x auto-derives the output schema from the return type):
   ```python
   from pydantic import BaseModel
   from typing import Optional

   class QueryResult(BaseModel):
       success: bool
       sql: Optional[str] = None
       data: list[dict] = []
       error: Optional[str] = None
       row_count: int = 0

   class SchemaResult(BaseModel):
       success: bool
       schema_: list[dict] = []
       error: Optional[str] = None

   class TableDataResult(BaseModel):
       success: bool
       table_name: str
       data: list[dict] = []
       error: Optional[str] = None
       row_count: int = 0
   ```

2. Update the FastMCP constructor at `backend/mcp_server.py:19`:
   ```python
   mcp = FastMCP(
       name="DatabaseMCPServer",
       version="0.2.0",
       description="Read-only access to the employees and departments SQLite database via dynamic SQL.",
       instructions="...",  # keep existing instructions
   )
   ```

3. Annotate each tool. For `query_database` (line 28):
   ```python
   @mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
   def query_database(question: str) -> QueryResult:
       ...
       return QueryResult(success=True, sql=generated_sql, data=..., row_count=...)
   ```
   Do the same for `get_database_schema` and `get_table_raw_data` — all three are read-only.

**Verify:** in Inspector, each tool now shows annotations and an output schema. The server description appears at the top.

---

## Step 4. Add MCP Resources alongside the tools

**What you learn:** the conceptual split between **tools** (actions you call) and **resources** (data you read). Clients render them very differently; some clients (like Claude Desktop) only show resources in the attachments tray.

**Files to change:** `backend/mcp_server.py`

**How:**

Add at the bottom of `mcp_server.py`, before `if __name__ == "__main__"`:

```python
import json

@mcp.resource("db://schema")
def schema_resource() -> str:
    """Full database schema as JSON."""
    return json.dumps(get_schema(), indent=2)

@mcp.resource("db://table/{name}")
def table_resource(name: str) -> str:
    """Raw rows from a specific table as JSON."""
    return json.dumps(get_table_data(name), indent=2)
```

**Verify:** in Inspector, click **List Resources** — you should see `db://schema` and the `db://table/{name}` template. Read `db://table/employees` to confirm.

**Why this matters:** the *same* underlying data is now accessible two ways — as a tool call (for LLM-driven queries) and as a resource (for direct reads, attachments, subscriptions later).

---

## Step 5. Add a second MCP server (make the registry real)

**What you learn:** the multi-server registry pattern in `backend/main.py:120` is theoretical with one server. Adding a second proves dynamic routing and forces you to think about tool-name collisions.

**Files to change:**
- New file: `backend/math_mcp_server.py`
- `start_server.ps1`
- `backend/main.py:121`

**How:**

1. Create `backend/math_mcp_server.py`:
   ```python
   from fastmcp import FastMCP
   import ast, operator

   mcp = FastMCP(
       name="MathMCPServer",
       version="0.1.0",
       description="Safe arithmetic evaluator. No code execution.",
   )

   _OPS = {
       ast.Add: operator.add, ast.Sub: operator.sub,
       ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.Pow: operator.pow, ast.USub: operator.neg,
   }

   def _eval(node):
       if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
           return node.value
       if isinstance(node, ast.BinOp):
           return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
       if isinstance(node, ast.UnaryOp):
           return _OPS[type(node.op)](_eval(node.operand))
       raise ValueError("unsupported expression")

   @mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
   def calculate(expression: str) -> dict:
       """Evaluate a basic arithmetic expression like '2+2*3' or '(5-1)**2'."""
       try:
           value = _eval(ast.parse(expression, mode="eval").body)
           return {"success": True, "expression": expression, "value": value}
       except Exception as e:
           return {"success": False, "expression": expression, "error": str(e)}

   if __name__ == "__main__":
       mcp.run(transport="http", host="127.0.0.1", port=8002, path="/mcp")
   ```

2. In `start_server.ps1`, after the `$mcpJob = Start-Job ...` block, add:
   ```powershell
   Write-Host "Starting Math MCP Server on http://127.0.0.1:8002 ..." -ForegroundColor Green
   $mathJob = Start-Job -ScriptBlock {
       Set-Location $using:PWD
       python backend/math_mcp_server.py
   }
   ```
   And in the `finally` block, also `Stop-Job -Job $mathJob`.

3. Update `backend/main.py:120`:
   ```python
   MCP_SERVER_REGISTRY = [
       "http://127.0.0.1:8001/mcp",
       "http://127.0.0.1:8002/mcp",
   ]
   ```

**Verify:** restart, open MCP Chat:
- Ask "What is 17 * 23?" → response badge `mcp_tool`, `tool_used: calculate`.
- Ask "Show employees in Engineering" → response badge `mcp_tool`, `tool_used: query_database`.

Now `TOOL_TO_SERVER_MAP` actually does dynamic routing. **Watch out:** if both servers register a tool with the same name, the second wins silently — that's the collision problem Step 6 fixes.

---

## Step 6. Show the tool-call trace in the UI (make the boundary visible)

**What you learn:** how to surface the MCP execution trace so the demo audience can *see* the LLM call a tool, watch the SQL appear, and follow the synthesis step. This is the visual that makes MCP click for people.

**Files to change:**
- `frontend/app.js` (find the function that renders MCP responses — search for `tool_used`)
- `frontend/style.css`

**How (sketch):**

The `/mcp-chat` response already returns `tool_used`, `tool_args`, `tool_result`, and `response`. Render an expandable panel under each assistant message:

```html
<details class="mcp-trace">
  <summary>via MCP — tool: query_database</summary>
  <div><strong>Server:</strong> http://127.0.0.1:8001/mcp</div>
  <div><strong>Args:</strong> <pre>{"question": "..."}</pre></div>
  <div><strong>SQL:</strong> <code>SELECT ...</code></div>
  <div><strong>Rows:</strong> 3</div>
</details>
```

Bonus: also extend `backend/main.py` to include `server_url` in the response (it's already known via `TOOL_TO_SERVER_MAP[tool_name]`).

**Verify:** after every MCP-routed reply, you can click open the trace and see exactly what happened across the boundary.

---

## Step 7. Add the Tasks primitive (the headline new spec feature)

**What you learn:** how MCP handles long-running / async / durable work without the client blocking. Tasks (SEP-1686) are the foundation the 2026 roadmap is building on.

**Files to change:** `backend/mcp_server.py`

**How (sketch):**

FastMCP 3.x exposes Tasks as an experimental feature. Wrap `query_database` so that for queries projected to be slow (large LIMIT, JOINs, etc.), the tool returns a task handle instead of inline data. The client polls until the result is ready.

For practice purposes, simulate a slow query with a `time.sleep(5)` to trigger the task path. The point is to learn the API, not to optimize SQLite.

```python
@mcp.tool(annotations={"readOnlyHint": True})
async def query_database(question: str, ctx: Context) -> QueryResult:
    if "slow_demo" in question:
        # Demonstrate the task pattern
        async with ctx.task() as task:
            await task.report_progress(0.0, "generating SQL")
            sql = generate_sql(question)
            await task.report_progress(0.5, "executing")
            time.sleep(5)
            data = execute_read_query(sql)
            return QueryResult(success=True, sql=sql, data=data["data"], row_count=len(data["data"]))
    # ... existing fast path
```

(Confirm the exact FastMCP 3.x API in their docs; the example above is illustrative — the surface may use `@mcp.task` or a `Task` return type.)

**Verify:** in Inspector, the slow query returns a task handle; you can poll its status; eventually the result arrives.

---

## Step 8. Code Mode (FastMCP 3.1) — solve the tool-catalog-bloat problem

**What you learn:** the most important new pattern in the FastMCP ecosystem in 2026. Instead of stuffing every tool's schema into the LLM context, the LLM gets meta-tools (`search_tools`, `inspect_tool`) and writes Python in a sandbox that chains `call_tool(...)` invocations. Massive context savings as the toolbox grows.

**Files to change:** `backend/main.py` (the side that loads tool declarations into Gemini)

**How (sketch):**

After Step 5 you have 4 tools across 2 servers. After more servers/tools (E2, F6, etc.) you'll have 10+. That's when Code Mode pays off. Once enabled in FastMCP, expose `search_tools` and `inspect_tool` to Gemini *instead of* the full tool list. Gemini calls them, finds the right tool, then calls it.

This is the step where this POC stops being a toy and becomes a realistic agent setup.

**Verify:** count the tokens in the system prompt before vs after. With the full catalog, it grows linearly with tools. With Code Mode, it's flat regardless of tool count.

---

That's the curriculum. Steps 1–6 are the foundation; 7 and 8 are the "now you're current with 2026" payoff. After Step 8, you'll have:

- Modern transport ✓
- Modern library ✓
- Inspector workflow ✓
- Proper metadata ✓
- Tools + Resources ✓
- Multi-server registry ✓ (proven, not theoretical)
- Visible execution boundary ✓
- Async/durable Tasks ✓
- Context-efficient tool dispatch ✓

---

# Backlog — pull these into the Learning Path as needed

Compact list of everything worth knowing but not in the curriculum yet. Sections roughly match priority within each theme.

## More spec 2025-11-25 features
- Tool/resource/prompt **icons** (SEP-973) — visual polish for clients.
- **URL-mode elicitation** (SEP-1036) — server redirects user to a webpage to gather input.
- Improved **enum elicitation** (SEP-1330) — titled/untitled, single/multi-select, defaults.
- **Tool calling inside sampling** (SEP-1577) — server asks client's LLM to run a tool-using loop.
- Default values for primitive elicitation types (SEP-1034).

## Older spec features still worth adding
- **Resource subscriptions** — clients subscribe to resource changes; server pushes updates.
- **MCP Prompts** — server-published prompt templates (`summarize_department(name)`).
- **Completions** for prompt/resource arguments (`completion/complete`).
- **Pagination** on `list_*` endpoints.
- **Logging notifications** (`notifications/message`) — surface them in the UI.
- **Progress notifications** for slow tools (subset of B1; standalone if you skip Tasks).
- **Cancellation** (`notifications/cancelled`).
- **Tool list change notifications** (`notifications/tools/list_changed`).

## FastMCP 3.x patterns
- **Search transforms** (paired with Code Mode in Step 8).
- **ToolTransform** — rename / rewrite / reshape an existing tool without forking it.
- **Namespace Transform** — prefix tools per server (`db_query_database`, `math_calculate`) — fixes the silent-collision bug from Step 5.
- **ResourcesAsTools / PromptsAsTools** — expose resources/prompts as tools for tool-only clients (Gemini older SDKs).
- **Custom Providers** — `FileSystemProvider`, `SkillsProvider`, `OpenAPIProvider`, `ProxyProvider`, `FastMCPProvider`.
- **OpenAPIProvider on `backend/main.py`** — auto-generate an MCP server from the existing FastAPI app.
- **Component-level authorization** + `AuthMiddleware`.
- **Component versioning + VersionFilter**.
- **Session-scoped state + per-session visibility** — replaces the in-memory `chat_sessions` dict in `main.py`.
- **OpenTelemetry instrumentation** — native OTel support in FastMCP 3.x.
- **Tool timeouts**, **hot reload**, **PingMiddleware**, **automatic threadpool**.

## Auth, safety, deployment
- **OAuth 2.1 + Resource Indicators (RFC 8707)** — bind tokens to specific MCP servers.
- **OpenID Connect Discovery 1.0** (SEP-797).
- **OAuth Client ID Metadata Documents / CIMD** (SEP-991) — replaces Dynamic Client Registration.
- **Incremental scope consent via `WWW-Authenticate`** (SEP-835).
- **403 on invalid Origin headers** + DNS rebinding hardening.
- **Replace keyword SQL filter** in `database.py:78` with `sqlglot` AST validation.
- **Add a destructive tool** with `destructiveHint=true` gated by user confirmation.
- **Per-tool rate limiting / quota** (saves Gemini 429s).

## 2026 roadmap items — track only, don't build yet
- **Stateless Streamable HTTP** — re-architecting session management for horizontal scale.
- **Task retry semantics & expiry policies** (planned, builds on Step 7).
- **DPoP — Demonstration of Proof-of-Possession** (SEP-1932).
- **Workload Identity Federation** (SEP-1933).
- **`.well-known` server metadata** for connection-less discovery.
- **Server-as-agent pattern** — MCP servers autonomously calling other MCP servers.
- **Triggers / event-driven updates**.

## Clients to verify against
- **Claude Desktop** — add the server to its config; confirm tools/resources/prompts appear.
- **Claude Code** — add via `/mcp`, call from the IDE.
- **VS 2026 / VS 2022** — Microsoft has been adding MCP integration across the VS family in 2026.

## Registries
- **Official MCP server registry** + **fastmcp.me** (1891+ servers as of April 2026) + **Smithery / mcp.so** — replace hardcoded URLs with a registry lookup.

---

## Sources verified April 2026

- [MCP Specification 2025-11-25 Changelog](https://modelcontextprotocol.io/specification/2025-11-25/changelog)
- [The 2026 MCP Roadmap](https://blog.modelcontextprotocol.io/posts/2026-mcp-roadmap/)
- [One Year of MCP: November 2025 Spec Release](https://blog.modelcontextprotocol.io/posts/2025-11-25-first-mcp-anniversary/)
- [What's New in FastMCP 3.0](https://jlowin.dev/blog/fastmcp-3-whats-new)
- [FastMCP Updates page](https://gofastmcp.com/updates)
