from __future__ import annotations

import asyncio
import os
import sys

from nous.config.settings import get_settings
from nous.infrastructure.logging.structured import get_logger
from nous.infrastructure.mcp_client.types import MCPServerConfig, MCPTool

logger = get_logger(__name__)


def _resolve_command(config: MCPServerConfig) -> str:
    """Return sys.executable if config.command is empty or the bare 'python' literal."""
    cmd = config.command
    if not cmd or cmd.strip() == "python":
        return sys.executable
    return cmd


async def list_tools(config: MCPServerConfig) -> list[MCPTool]:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    async def _inner() -> list[MCPTool]:
        env = {**os.environ, **config.headers} if config.headers else None
        params = StdioServerParameters(command=_resolve_command(config), args=config.args, env=env)
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            result = await session.list_tools()
            tools = []
            for tool in result.tools:
                tools.append(
                    MCPTool(
                        name=f"{config.name}__{tool.name}",
                        description=tool.description or "",
                        input_schema=tool.input_schema if tool.input_schema else {},
                        server_name=config.name,
                        original_name=tool.name,
                    )
                )
            return tools

    try:
        timeout = float(get_settings().mcp_client.request_timeout_seconds)
        return await asyncio.wait_for(_inner(), timeout=timeout)
    except Exception as e:
        logger.warning("stdio_client list_tools failed (%s): %s", config.command, e)
        return []


async def call_tool(config: MCPServerConfig, tool_name: str, args: dict) -> dict:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from mcp.types import TextContent

    async def _inner() -> dict:
        env = {**os.environ, **config.headers} if config.headers else None
        params = StdioServerParameters(command=_resolve_command(config), args=config.args, env=env)
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, args)
            content_parts = []
            for item in result.content:
                if isinstance(item, TextContent):
                    content_parts.append(item.text)
                else:
                    content_parts.append(str(item))
            return {"result": "\n".join(content_parts), "isError": result.is_error}

    try:
        timeout = float(get_settings().mcp_client.request_timeout_seconds)
        return await asyncio.wait_for(_inner(), timeout=timeout)
    except Exception as e:
        logger.warning("stdio_client call_tool failed (%s/%s): %s", config.command, tool_name, e)
        return {"error": str(e)}
