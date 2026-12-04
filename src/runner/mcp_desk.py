"""
In-process MCP server exposing the Project Desk tools to a desk session: a
project manager's tools to a `pm` job, `desk_order` and `record_verdict` to a
work order's evaluator (`desk_tools.specs_for(role)`).

Skills opt in with the `needs-desk-mcp` tag. The tools themselves — what they
check, what they write — are in `src/desk/tools.py`; this module only adapts
them to the SDK. Each session's server is built around ITS job (a closure,
like the dispatch server), and the desk a tool acts on is read from that
job's payload, never from a tool argument.

There is deliberately no job-dispatch tool here: a PM starts work through
work orders (Project Desk phase 2), which carry their own allowlist.
"""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import create_sdk_mcp_server, tool

from src.desk import tools as desk_tools

SERVER_NAME = "desk"
TOOL_NAMES: tuple[str, ...] = tuple(
    f"mcp__{SERVER_NAME}__{spec.name}" for spec in desk_tools.TOOL_SPECS)


def _bind(spec: desk_tools.ToolSpec, job: Any):
    @tool(spec.name, spec.description, spec.schema)
    async def _tool(args: dict[str, Any]) -> dict[str, Any]:
        return await desk_tools.call(spec.name, job, args)

    return _tool


def _specs_for(job: Any) -> tuple[desk_tools.ToolSpec, ...]:
    """The tools THIS job's desk role is given: a manager's are not an
    evaluator's, and a job the Desk did not create gets none."""
    ctx = desk_tools.context_from_job(job)
    return desk_tools.specs_for(ctx.role) if ctx is not None else ()


def tool_names_for(job: Any) -> tuple[str, ...]:
    return tuple(f"mcp__{SERVER_NAME}__{spec.name}" for spec in _specs_for(job))


def create_server(job: Any):
    """Return an McpSdkServerConfig for the `desk` server, bound to `job`."""
    return create_sdk_mcp_server(
        name=SERVER_NAME,
        version="0.2.0",
        tools=[_bind(spec, job) for spec in _specs_for(job)],
    )
