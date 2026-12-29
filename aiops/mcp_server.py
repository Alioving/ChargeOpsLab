"""Expose the read-only tools over the Model Context Protocol (stdio).

Run:  CHARGEOPS_API_KEY=demo-ops-b python -m aiops.mcp_server
The identity is fixed when the process starts; the connected model cannot change it.
"""
import os
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as Refused

import engine

from .agent import build
from .security import authenticate
from .settings import Settings
from .tools import ToolBox, ToolError


def create(key: str | None) -> MCPServer:
    settings = Settings.from_env()
    who = authenticate(key, settings.env)
    if not who:
        raise SystemExit("Set CHARGEOPS_API_KEY to a valid key")
    if not engine.directory(engine.DEMO).exists():
        engine.seed()
    tools = ToolBox(who, build(settings).retriever)
    server = MCPServer("chargeops")

    def run(tool: str, argument: str) -> dict[str, Any]:
        try:
            return getattr(tools, tool)(argument)
        except ToolError as exc:
            raise Refused(str(exc)) from exc

    @server.tool()
    def get_timeline(order: str) -> dict[str, Any]:
        """Diagnose one charging session, for example B201. Read-only."""
        return run("get_timeline", order)

    @server.tool()
    def get_billing(order: str) -> dict[str, Any]:
        """Compare platform and operator bills for one order. Read-only."""
        return run("get_billing", order)

    @server.tool()
    def search_knowledge(query: str) -> dict[str, Any]:
        """Search the runbooks this identity may read."""
        return run("search_knowledge", query)

    return server


if __name__ == "__main__":
    create(os.environ.get("CHARGEOPS_API_KEY")).run()
