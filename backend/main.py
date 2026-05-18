from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
import os
import json
import time
from typing import Optional
import google.generativeai as genai
from dotenv import load_dotenv
from fastmcp import Client

# Load environment variables
load_dotenv()

# Import local modules
from backend.database import init_db, execute_read_query, get_schema, get_table_data
from backend.llm_service import generate_sql

# Configure Gemini
API_KEY = os.getenv("GEMINI_API_KEY")
genai.configure(api_key=API_KEY)

# ============================================================
# SESSION MANAGEMENT FOR MCP CHAT
# ============================================================
# Store chat sessions: session_id -> {"chat": ChatSession, "last_accessed": timestamp}
chat_sessions: dict = {}
SESSION_TIMEOUT = 3600  # 1 hour timeout for inactive sessions

def cleanup_old_sessions():
    """Remove sessions older than SESSION_TIMEOUT."""
    current_time = time.time()
    expired = [sid for sid, data in chat_sessions.items() 
               if current_time - data["last_accessed"] > SESSION_TIMEOUT]
    for sid in expired:
        del chat_sessions[sid]

def get_or_create_chat_session(session_id: str):
    """Get existing chat session or create a new one."""
    cleanup_old_sessions()
    
    # Ensure model is initialized
    if mcp_chat_model is None:
        raise HTTPException(status_code=503, detail="MCP Chat model is initializing. Please try again in a few seconds.")

    if session_id not in chat_sessions:
        # Create new chat session
        chat_sessions[session_id] = {
            "chat": mcp_chat_model.start_chat(),
            "last_accessed": time.time()
        }
    else:
        # Update last accessed time
        chat_sessions[session_id]["last_accessed"] = time.time()
    
    return chat_sessions[session_id]["chat"]

# Global model variable (initialized in startup)
mcp_chat_model = None

# Max model↔tool turns per /mcp-chat request (avoids infinite loops if the model keeps calling tools)
MAX_MCP_TOOL_ROUNDS = 8


def _collect_function_calls_from_response(response) -> list:
    """Return all FunctionCall protos from the first candidate (Gemini may use multiple parts)."""
    if not response.candidates:
        return []
    parts = response.candidates[0].content.parts
    return [
        p.function_call
        for p in parts
        if p and "function_call" in p and p.function_call and p.function_call.name
    ]


def _response_text_best_effort(response) -> str:
    """Return user-visible text; never stringify the raw SDK response object."""
    try:
        return response.text
    except (ValueError, IndexError, AttributeError):
        if not response.candidates:
            return (
                "No model response was returned (empty candidates). "
                "The prompt may have been blocked or the request failed."
            )
        parts = response.candidates[0].content.parts
        texts = [p.text for p in parts if p and "text" in p and p.text]
        if texts:
            return "\n".join(texts)
        return (
            "The model returned a non-text response. If you were expecting data, "
            "try rephrasing your question or clear the chat session and try again."
        )


async def _invoke_mcp_tool(tool_name: str, tool_args: dict) -> dict:
    """Call the tool on its registered MCP server and parse JSON content."""
    server_url = TOOL_TO_SERVER_MAP.get(tool_name)
    if not server_url:
        return {"error": f"No server registered for tool: {tool_name}"}
    try:
        async with Client(server_url) as mcp_client:
            mcp_result = await mcp_client.call_tool(tool_name, tool_args)
            if mcp_result and getattr(mcp_result, "content", None):
                result_text = mcp_result.content[0].text if mcp_result.content else "{}"
                try:
                    return json.loads(result_text)
                except json.JSONDecodeError:
                    return {"raw": result_text, "error": "MCP result was not valid JSON"}
            return {"error": "No result from MCP server"}
    except Exception as mcp_error:
        return {"error": f"MCP server error ({server_url}): {str(mcp_error)}"}


# Modern lifespan approach (replaces deprecated @app.on_event("startup"))
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: initialize DB and discover MCP tools on startup."""
    global mcp_chat_model
    init_db()
    
    # Aggregated tool discovery from all independent servers
    try:
        print("Discovering tools from all registered MCP servers...")
        mcp_tools = await get_tools_from_all_mcp_servers()
        decls = list(mcp_tools.function_declarations)
        names = [d.name for d in decls if d.name]
        tool_instruction_suffix = ""
        mcp_tool_config = None
        if decls:
            tool_list = ", ".join(names)
            tool_instruction_suffix = (
                f"\n\nREGISTERED MCP TOOLS — you may ONLY call tools whose names appear in this list "
                f"(exact spelling): {tool_list}.\n"
                "- Questions about employees, departments, salaries, roles, etc.: use query_database "
                "with the user's request as the natural-language `question` argument.\n"
                "- To see tables/columns: use get_database_schema.\n"
                "- To read an entire table by name: use get_table_raw_data.\n"
                "Do not invent tool names (e.g. list_tables or sql-server:…); they will fail."
            )
            # Note: Gemini rejects allowed_function_names unless mode is ANY.
            # We keep AUTO so the model can also reply with plain text when no tool is needed;
            # the system instruction above already restricts callable names.
            mcp_tool_config = {
                "function_calling_config": {"mode": "auto"}
            }
        mcp_chat_model = genai.GenerativeModel(
            model_name='gemini-flash-latest',
            system_instruction=MCP_CHAT_SYSTEM_INSTRUCTION + tool_instruction_suffix,
            tools=[mcp_tools] if decls else [],
            tool_config=mcp_tool_config,
        )
        print(f"MCP Chat model initialized with {len(decls)} tools from aggregated registry.")
    except Exception as e:
        print(f"Failed to discover MCP tools: {e}")
        mcp_chat_model = genai.GenerativeModel(
            model_name='gemini-flash-latest',
            system_instruction=MCP_CHAT_SYSTEM_INSTRUCTION
        )
    
    yield  # Application runs here
    
    # Shutdown cleanup (if needed)
    print("Shutting down application...")

app = FastAPI(lifespan=lifespan)

# Enable CORS for development convenience
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class QueryRequest(BaseModel):
    question: str

class MCPChatRequest(BaseModel):
    message: str
    session_id: Optional[str] = None

# ============================================================
# MCP CHAT ENDPOINT - LLM decides whether to use MCP tools
# ============================================================

# ============================================================
# DYNAMIC MCP TOOL DISCOVERY & MULTI-SERVER REGISTRY
# ============================================================

# Registry of independent MCP servers (can be local or remote URLs)
MCP_SERVER_REGISTRY = [
    "http://127.0.0.1:8001/mcp",
    # Add external servers here, e.g., "https://mcp.external-api.com/mcp"
]

# Map to store which tool belongs to which server URL for dynamic routing
TOOL_TO_SERVER_MAP = {}

def convert_json_schema_to_gemini_schema(json_schema: dict):
    """Recursively convert JSON Schema to genai.protos.Schema format."""
    type_map = {
        "string": genai.protos.Type.STRING,
        "number": genai.protos.Type.NUMBER,
        "integer": genai.protos.Type.INTEGER,
        "boolean": genai.protos.Type.BOOLEAN,
        "object": genai.protos.Type.OBJECT,
        "array": genai.protos.Type.ARRAY,
    }
    
    schema_type = type_map.get(json_schema.get("type", "object"), genai.protos.Type.OBJECT)
    
    properties = {}
    if "properties" in json_schema:
        for key, value in json_schema["properties"].items():
            properties[key] = convert_json_schema_to_gemini_schema(value)
            
    return genai.protos.Schema(
        type=schema_type,
        properties=properties,
        required=json_schema.get("required", []),
        description=json_schema.get("description", "")
    )

async def get_tools_from_all_mcp_servers():
    """Fetch tool definitions from all registered MCP servers and aggregate them."""
    global TOOL_TO_SERVER_MAP
    TOOL_TO_SERVER_MAP = {} # Reset map
    
    all_function_declarations = []
    
    for server_url in MCP_SERVER_REGISTRY:
        try:
            print(f"Connecting to MCP server at {server_url}...")
            async with Client(server_url) as mcp_client:
                mcp_tools_list = await mcp_client.list_tools()
                
                for tool in mcp_tools_list:
                    # Register tool-to-server mapping for routing
                    TOOL_TO_SERVER_MAP[tool.name] = server_url
                    
                    # Convert MCP tool to Gemini FunctionDeclaration
                    gemini_params = convert_json_schema_to_gemini_schema(tool.inputSchema)
                    decl = genai.protos.FunctionDeclaration(
                        name=tool.name,
                        description=tool.description,
                        parameters=gemini_params
                    )
                    all_function_declarations.append(decl)
            print(f"Discovered {len(mcp_tools_list)} tools from {server_url}")
        except Exception as e:
            print(f"Failed to connect to MCP server at {server_url}: {e}")
            
    return genai.protos.Tool(function_declarations=all_function_declarations)

# System instruction for the MCP chat
MCP_CHAT_SYSTEM_INSTRUCTION = """You are a helpful assistant that can answer general questions and also query complex datasets through independent MCP servers.

Multiple MCP servers are connected to this interface. Each server provides specialized tools.

CRITICAL FOR FOLLOW-UP QUESTIONS:
If the user asks a follow-up question that refers to previous results or context (e.g., "who is that?", "how many of them?", "show their roles"), you MUST rephrase the user's request into a COMPREHENSIVE and SELF-CONTAINED natural language query for the tool. Use the conversation history to resolve all pronouns and ambiguous references before calling the tool.

Always be helpful and concise in your responses."""

@app.post("/mcp-chat")
async def mcp_chat(request: MCPChatRequest):
    """
    MCP Chat endpoint - LLM decides whether to use MCP tools based on user intent.
    
    Flow:
    1. Send user message to Gemini with tool definitions (with session persistence)
    2. If Gemini calls tool(s), invoke the MCP server(s); repeat until the model returns text
    3. Return JSON suitable for the frontend (no raw SDK repr strings)
    """
    from google.generativeai.types import content_types

    try:
        user_message = request.message
        session_id = request.session_id
        
        # Generate session ID if not provided
        if not session_id:
            import uuid
            session_id = str(uuid.uuid4())
        
        chat = get_or_create_chat_session(session_id)
        response = chat.send_message(user_message)

        used_mcp = False
        primary_tool_name = None
        primary_tool_args = None
        primary_tool_result = None

        for _ in range(MAX_MCP_TOOL_ROUNDS):
            fcs = _collect_function_calls_from_response(response)
            if not fcs:
                text = _response_text_best_effort(response)
                if used_mcp:
                    return {
                        "type": "mcp_tool",
                        "session_id": session_id,
                        "tool_used": primary_tool_name,
                        "tool_args": primary_tool_args,
                        "tool_result": primary_tool_result,
                        "response": text,
                    }
                return {
                    "type": "direct",
                    "session_id": session_id,
                    "tool_used": None,
                    "response": text,
                }

            used_mcp = True
            fr_parts = []
            for fc in fcs:
                tool_name = fc.name
                tool_args = dict(fc.args) if fc.args else {}
                mcp_result_data = await _invoke_mcp_tool(tool_name, tool_args)
                if primary_tool_name is None:
                    primary_tool_name = tool_name
                    primary_tool_args = tool_args
                    primary_tool_result = mcp_result_data
                fr_parts.append({
                    "function_response": {
                        "name": tool_name,
                        "response": {"result": mcp_result_data},
                    }
                })

            response = chat.send_message(content_types.to_content({"parts": fr_parts}))

        text = _response_text_best_effort(response)
        return {
            "type": "mcp_tool",
            "session_id": session_id,
            "tool_used": primary_tool_name,
            "tool_args": primary_tool_args,
            "tool_result": primary_tool_result,
            "response": text,
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"MCP Chat error: {str(e)}")

@app.delete("/mcp-chat/session/{session_id}")
async def clear_chat_session(session_id: str):
    """Clear a chat session to start fresh."""
    if session_id in chat_sessions:
        del chat_sessions[session_id]
        return {"message": "Session cleared", "session_id": session_id}
    return {"message": "Session not found", "session_id": session_id}

# ============================================================
# EXISTING ENDPOINTS (unchanged)
# ============================================================

@app.post("/query")
async def query_database(request: QueryRequest):
    question = request.question
    if not question:
        raise HTTPException(status_code=400, detail="No question provided")

    # 1. Generate SQL
    generated_sql_query = generate_sql(question)
    
    # 2. Execute SQL
    result = execute_read_query(generated_sql_query)
    
    response = {
        "sql": generated_sql_query,
        "data": result.get("data", []),
        "error": result.get("error")
    }
    
    return response

@app.get("/schema")
async def get_database_schema():
    """Get schema information for all tables."""
    result = get_schema()
    if result.get("error"):
        raise HTTPException(status_code=500, detail=result["error"])
    return result

@app.get("/tables/{table_name}/data")
async def get_table_raw_data(table_name: str):
    """Get all raw data from a specific table."""
    result = get_table_data(table_name)
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    return result

# Mount frontend directory to serve static files
frontend_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend")
app.mount("/", StaticFiles(directory=frontend_path, html=True), name="frontend")

