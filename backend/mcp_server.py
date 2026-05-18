"""
MCP Server for Database Queries

This FastMCP server exposes tools for querying the employees and departments database.
The LLM uses the tool descriptions to decide when to invoke these tools.
"""

from fastmcp import FastMCP
from pydantic import BaseModel, Field, ConfigDict
from typing import Optional, Any
import sys
import os

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.database import execute_read_query, get_schema, get_table_data
from backend.llm_service import generate_sql


# Output schemas — FastMCP 3.x derives the tool's output schema from these
# Pydantic models, so clients (and the LLM) get a typed contract.
class QueryResult(BaseModel):
    success: bool
    sql: Optional[str] = None
    data: list[dict[str, Any]] = Field(default_factory=list)
    error: Optional[str] = None
    row_count: int = 0


class SchemaResult(BaseModel):
    # `schema` collides with Pydantic v2's reserved attribute, so we name the
    # field `schema_` internally but serialize it as "schema" on the wire.
    model_config = ConfigDict(populate_by_name=True)

    success: bool
    schema_: list[dict[str, Any]] = Field(
        default_factory=list, alias="schema", serialization_alias="schema"
    )
    error: Optional[str] = None


class TableDataResult(BaseModel):
    success: bool
    table_name: str
    data: list[dict[str, Any]] = Field(default_factory=list)
    error: Optional[str] = None
    row_count: int = 0


# Create FastMCP server with clear description for tool discovery
mcp = FastMCP(
    name="DatabaseMCPServer",
    version="0.2.0",
    instructions="""
    Read-only access to the employees and departments SQLite database via dynamic SQL.
    Use this server when users ask about employees, departments, salaries, roles, budgets, managers, or locations.
    """
)


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def query_database(question: str) -> QueryResult:
    """
    Query the employees and departments database using natural language.
    
    Use this tool for ANY questions about:
    - Employees (names, roles, salaries, locations)
    - Departments (names, budgets, managers, locations)
    - Relationships between employees and departments
    - Salary information and comparisons
    - Role and position queries
    - Location-based queries
    - Manager assignments
    
    Args:
        question: Natural language question about employees or departments
        
    Returns:
        Dictionary with generated SQL, query results, and any errors
    """
    try:
        # Generate SQL from natural language using LLM
        generated_sql = generate_sql(question)
        
        # Execute the query
        result = execute_read_query(generated_sql)
        
        return QueryResult(
            success=True,
            sql=generated_sql,
            data=result.get("data", []),
            error=result.get("error"),
            row_count=len(result.get("data", [])),
        )
    except Exception as e:
        return QueryResult(success=False, error=str(e))


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def get_database_schema() -> SchemaResult:
    """
    Get the database schema including all tables and their columns.
    
    Use this tool when users want to:
    - See what tables exist in the database
    - Understand the database structure
    - Know what columns are available
    - Learn about table relationships
    
    Returns:
        Dictionary with schema information for all tables
    """
    try:
        result = get_schema()
        return SchemaResult(
            success=True,
            schema=result.get("schema", []),
            error=result.get("error"),
        )
    except Exception as e:
        return SchemaResult(success=False, error=str(e))


@mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
def get_table_raw_data(table_name: str) -> TableDataResult:
    """
    Get all raw data from a specific database table.
    
    Use this tool when users want to:
    - See all data in a specific table
    - View raw/unfiltered table contents
    - Export or review complete table data
    
    Args:
        table_name: Name of the table (either 'employees' or 'departments')
        
    Returns:
        Dictionary with all rows from the specified table
    """
    try:
        result = get_table_data(table_name)
        return TableDataResult(
            success=True,
            table_name=table_name,
            data=result.get("data", []),
            error=result.get("error"),
            row_count=len(result.get("data", [])),
        )
    except Exception as e:
        return TableDataResult(success=False, table_name=table_name, error=str(e))


if __name__ == "__main__":
    # Streamable HTTP transport. FastMCP defaults to ws="websockets-sansio", which requires
    # newer Uvicorn; override to "auto" so 0.34.x works (see uvicorn WS_PROTOCOLS).
    mcp.run(
        transport="http",
        host="127.0.0.1",
        port=8001,
        path="/mcp",
        uvicorn_config={"ws": "auto"},
    )
