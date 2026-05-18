# Chat-to-Data Application

A powerful natural language interface for querying and exploring databases using Gemini LLM and Model Context Protocol (MCP).

## Documentation
- [README.md](README.md)
- [ARCHITECTURE.md](ARCHITECTURE.md)

## Overview

This application allows users to interact with a database using natural language. It leverages Google's Gemini models for both standard text-to-SQL generation and advanced tool-calling through a custom MCP server.

## Two Chat Modes

The UI exposes two distinct chat experiences side-by-side, so you can compare the same NLP-to-SQL capability with and without an MCP layer:

| Sidebar item | What it demonstrates | Endpoint |
| :--- | :--- | :--- |
| **Chat** | Direct NLP &rarr; SQL &rarr; data. Your question goes straight to Gemini, which generates a SQLite query that the backend runs against the `employees` and `departments` tables. No MCP, no tools, no chat history. | `POST /query` |
| **MCP Chat** | Dual-purpose assistant. Gemini decides per-message whether the question is general chat (answered directly) or a database question (routed through the MCP server's published tools). The MCP server owns SQL generation; the LLM never touches the database directly. Conversation context is preserved, so follow-ups work. The backend may run **several model↔tool rounds** in one request (capped) until the model produces a text answer—useful when the model chains tools or needs another pass after seeing results. | `POST /mcp-chat` |

The response badge in MCP Chat shows `direct` when no tool was called and `mcp_tool` when at least one MCP tool was invoked. Bot messages are rendered with a **small, HTML-safe markdown subset** (bold, italic, inline code, lists, paragraphs). Clear a stuck or noisy thread with `DELETE /mcp-chat/session/{session_id}`.

## Features

- **Natural Language Querying**: Ask questions like "Who works in Engineering?" or "Show me the top 3 salaries" and get real-time SQL results.
- **MCP Integration**: Uses **FastMCP 3.x** with **streamable HTTP** (default server URL `http://127.0.0.1:8001/mcp`). Database tools (`query_database`, `get_database_schema`, `get_table_raw_data`) are exposed to the LLM with **Pydantic-typed outputs** so discovery returns a clear JSON contract. Tools are aggregated at startup from `MCP_SERVER_REGISTRY` in `backend/main.py`; add another base URL to register more servers.
- **Schema Explorer**: Dynamically view the database structure and table definitions.
- **Raw Data Viewer**: Inspect the contents of tables directly from the UI.
- **Self-Healing Database**: The SQLite database (`backend/chat_data.db`) is automatically initialized and seeded on application startup.

## Tech Stack

- **Frontend**: Vanilla JavaScript, HTML5, CSS3
- **Backend**: FastAPI (Python)
- **AI/LLM**: Google Gemini (`gemini-flash-latest`)
- **MCP**: FastMCP 3.x for Python (streamable **HTTP** transport; MCP endpoint path `/mcp`)
- **Database**: SQLite

## Getting Started

### Prerequisites

- Python 3.10+
- A Gemini API Key (get one at [Google AI Studio](https://aistudio.google.com/))

### Setup

1. **Clone the repository**:
   ```bash
   git clone <repository-url>
   cd test-dynamic-sql
   ```

2. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure Environment Variables**:
   Create a `.env` file in the root directory with your Gemini API key:
   ```env
   GEMINI_API_KEY=your_api_key_here
   ```

### Running the Application

The project includes convenient PowerShell scripts to manage the servers:

**To Start:**
```powershell
.\start_server.ps1
```

**To Stop:**
```powershell
.\stop_server.ps1
```

The start script will:
1. Start the **MCP Server** on port **8001** (streamable HTTP MCP endpoint **`http://127.0.0.1:8001/mcp`** — the URL registered in `MCP_SERVER_REGISTRY` for tool discovery)
2. **Wait** until port 8001 accepts connections so FastAPI’s startup tool discovery does not race the MCP process
3. Start the **Main API Server** (FastAPI + static frontend) on `http://127.0.0.1:8000` via `uvicorn`

Open your browser to [http://127.0.0.1:8000](http://127.0.0.1:8000) to start using the app.

## Project Structure

- `backend/`: Core logic
  - `main.py`: FastAPI application and LLM orchestration
  - `mcp_server.py`: FastMCP server implementation
  - `database.py`: SQLite database management and seeding
  - `llm_service.py`: Direct SQL generation service
- `frontend/`: UI files
  - `index.html`, `style.css`, `app.js`
- `start_server.ps1`: Automation script for server startup
- `stop_server.ps1`: Automation script for server shutdown
- `requirements.txt`: Python dependencies
