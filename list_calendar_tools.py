# Calendar MCP가 어떤 도구를 주는지 이름만 출력 (Gemini 호출 없음)
# 사용: python list_calendar_tools.py
import asyncio
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
from workspace_auth import auth_header_provider


async def main():
    ts = McpToolset(connection_params=StreamableHTTPConnectionParams(url="https://calendarmcp.googleapis.com/mcp/v1"),
                    header_provider=auth_header_provider)
    try:
        tools = await ts.get_tools()
        print(f"Calendar MCP 도구 {len(tools)}개")
        for t in tools:
            print(f"- {t.name}: {(t.description or '').strip().splitlines()[0][:120] if t.description else ''}")
    finally:
        await ts.close()

asyncio.run(main())
