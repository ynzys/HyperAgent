"""Deterministic local MCP fixture for the Industry Intelligence experiment."""

from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP


server = FastMCP("Industry Intelligence experiment")


@server.tool()
def industry_context(topic: str) -> str:
    """Return fixed benchmark context for an industry topic."""

    return json.dumps(
        {
            "topic": topic,
            "source": "local industry-intelligence experiment fixture",
            "as_of": "2026-09-04",
            "note": "This deterministic fixture validates MCP wiring only. It is not market evidence.",
        }
    )


if __name__ == "__main__":
    server.run()
