# Calendar MCP 도구의 입력 항목(스키마)을 docs/calendar_tools_schema.json 으로 저장 (Gemini 호출 없음)
# 사용: python dump_calendar_schemas.py
# 저장되는 것은 도구 이름·설명·입력 항목뿐이고 토큰이나 일정 내용은 없다.
import asyncio
import json
from pathlib import Path

from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
from workspace_auth import auth_header_provider

OUT = Path(__file__).resolve().parent / "docs" / "calendar_tools_schema.json"


def _schema(tool) -> dict:
    raw = getattr(tool, "_mcp_tool", None) or getattr(tool, "mcp_tool", None)
    if raw is not None and getattr(raw, "inputSchema", None):
        return raw.inputSchema
    decl = tool._get_declaration()
    return decl.model_dump(mode="json", exclude_none=True) if decl else {}


async def main():
    ts = McpToolset(connection_params=StreamableHTTPConnectionParams(url="https://calendarmcp.googleapis.com/mcp/v1"),
                    header_provider=auth_header_provider)
    try:
        tools = await ts.get_tools()
        out = [{"name": t.name, "description": t.description or "", "input_schema": _schema(t)} for t in tools]
        OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"저장: {OUT} ({len(out)}개 도구)")
    finally:
        await ts.close()

asyncio.run(main())
