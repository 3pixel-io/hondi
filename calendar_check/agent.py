# 1단계 연결 확인용 에이전트: Calendar MCP 하나만 붙여서 "내 일정"을 읽어 본다
import datetime
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from google.adk.agents.llm_agent import LlmAgent
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from workspace_auth import auth_header_provider  # noqa: E402

load_dotenv(Path(__file__).resolve().with_name(".env"), override=True)
os.environ["ADK_ENABLE_MCP_GRACEFUL_ERROR_HANDLING"] = "1"

calendar_mcp = McpToolset(
    connection_params=StreamableHTTPConnectionParams(url="https://calendarmcp.googleapis.com/mcp/v1"),
    header_provider=auth_header_provider,
)

today = datetime.datetime.now().strftime("%Y-%m-%d (%A)")
root_agent = LlmAgent(
    model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
    name="calendar_check",
    instruction=f"""너는 사용자의 Google Calendar를 확인하는 도우미다. 오늘은 {today}, 시간대는 Asia/Seoul이다.
캘린더 질문에는 반드시 Calendar MCP 도구를 써서 답한다. 도구가 오류를 내면 오류 내용을 그대로 알려 준다.
'도구 목록'을 물으면 네가 쓸 수 있는 도구 이름과 한 줄 설명을 모두 나열한다.""",
    tools=[calendar_mcp],
)
