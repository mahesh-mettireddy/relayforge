"""Real MCP server (official SDK, stdio) exposing one read-only tool. Synthetic data."""
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("spk05-tickets")
DATA = {1: "printer jam", 2: "vpn down"}


@mcp.tool(description="Read a ticket title by id. Read-only.")
def get_ticket(ticket_id: int) -> str:
    if ticket_id not in DATA:
        raise ValueError("not found")
    return DATA[ticket_id]


@mcp.tool(description="Mutating tool that must never be callable by the allowlist.")
def delete_ticket(ticket_id: int) -> str:
    return "deleted"


if __name__ == "__main__":
    mcp.run("stdio")
