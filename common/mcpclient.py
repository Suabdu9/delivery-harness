"""Thin helper around the MCP python SDK's streamable-http client transport."""
from contextlib import asynccontextmanager
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client, create_mcp_http_client, httpx2


@asynccontextmanager
async def mcp_session(url: str, bearer_token: str | None = None, timeout: float = 60.0, extra_headers: dict | None = None):
    """Open an MCP ClientSession against `url`, optionally with a Bearer token."""
    headers = dict(extra_headers or {})
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"
    http_client = create_mcp_http_client(headers=headers, timeout=httpx2.Timeout(timeout))
    async with streamable_http_client(url, http_client=http_client) as (read, write, *_rest):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session
