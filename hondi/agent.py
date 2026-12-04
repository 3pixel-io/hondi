# 혼디 루트 에이전트
#   1턴: 프로필 → 탐색(병렬) → 정리 → 매칭 → "진행할까요?" (승인 대기)
#   2턴: 사용자가 "진행" → 일정 조율(내 빈 시간 × 참가자 시간, 최대 5회) → 모임 설계(캘린더 등록·초대·진행안)
import datetime
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent
from google.adk.models.google_llm import Gemini
from google.genai import types
from google.adk.tools import google_search
from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
from mcp import StdioServerParameters

from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams

from .grounding import filter_opportunities, make_source_collector, reset_run_state
from .router import CalendarReport, HondiRouter, SearchSuggestions
from .scheduling import create_meeting_event, mark_awaiting_approval, pick_slot, save_group
from .schemas import Opportunities, Profile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from workspace_auth import auth_header_provider  # noqa: E402  (캘린더 OAuth 토큰, .secrets/ 에서 읽음)
load_dotenv(HERE / ".env", override=True)
os.environ.setdefault("ADK_ENABLE_MCP_GRACEFUL_ERROR_HANDLING", "1")  # MCP 오류를 멈추지 않고 결과로 돌려받기
MODEL_ID = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
# 429(호출 한도)·503이 나면 기다렸다가 자동으로 다시 부른다 (최대 5번, 2초→4초→8초…)
MODEL = Gemini(
    model=MODEL_ID,
    retry_options=types.HttpRetryOptions(attempts=5, initial_delay=2, max_delay=30, exp_base=2,
                                         http_status_codes=[429, 503]),
)
# HONDI_PARALLEL=0 이면 탐색 3개를 차례로 실행한다 (호출 한도가 빡빡할 때)
PARALLEL = os.getenv("HONDI_PARALLEL", "1") != "0"
TODAY = datetime.date.today().strftime("%Y-%m-%d (%a)")

# ── 1. 프로필 ─────────────────────────────────────────────
profile_agent = LlmAgent(
    name="profile",
    model=MODEL,
    description="사용자 문장에서 관심사·수준·지역·시간·반복 여부를 뽑는다",
    instruction=f"""오늘은 {TODAY}이다. 사용자의 말에서 모임 프로필을 뽑아라.
- 사용자가 말한 것만 쓴다. 말하지 않은 값은 null 또는 빈 목록으로 두고 지어내지 않는다.
- '계속 공부하고 싶다', '매주' 같은 표현이 있으면 recurring에 '매주'를 넣는다.
- 지역이나 가능 시간이 빠졌으면 missing에 'region' / 'availability'를 넣는다.""",
    output_schema=Profile,
    output_key="profile",
)

# ── 2. 기회 탐색 ×3 (병렬, Google 검색) ─────────────────────
def _explorer(kind: str, what: str) -> LlmAgent:
    return LlmAgent(
        name=f"explore_{kind}",
        model=MODEL,
        description=f"제주의 {what}을 Google 검색으로 찾는다",
        instruction=f"""오늘은 {TODAY}이다. 사용자 프로필: {{profile}}
Google 검색으로 제주(특히 제주시)에서 이 관심사와 관련된 {what}을 찾아라.
- 한국어로 검색하고, 오늘 이후의 일정이나 지금도 운영 중인 곳을 우선한다.
- 찾은 것마다 한 줄로: 제목 / 날짜(있으면) / 장소 / 정기 여부 / 한 줄 설명.
- 검색 결과에 없는 내용은 쓰지 않는다. 못 찾았으면 '찾지 못함'이라고만 쓴다.""",
        tools=[google_search],
        output_key=f"{kind}_raw",
        after_model_callback=make_source_collector(kind),
    )


_explorers = [
    _explorer("meetups", "정기 모임·스터디·동호회"),
    _explorer("events", "행사·해커톤·밋업·세미나"),
    _explorer("places", "모임 장소(청년 공간·스터디 공간 등 공공장소)"),
]
explore_parallel = (ParallelAgent if PARALLEL else SequentialAgent)(
    name="explore",
    description="정기 모임·행사·장소를 찾는다 (기본: 동시에)",
    sub_agents=_explorers,
)

# ── 3. 정리 (분류 + 코드 필터) ─────────────────────────────
organize_agent = LlmAgent(
    name="organize",
    model=MODEL,
    description="탐색 결과를 종류별로 정리하고 정기 모임이 있는지 판단한다",
    instruction=f"""오늘은 {TODAY}이다. 세 탐색 결과를 하나의 목록으로 정리하라.

[정기 모임 탐색] {{meetups_raw}}
[정기 모임 출처] {{sources_meetups}}
[행사 탐색] {{events_raw}}
[행사 출처] {{sources_events}}
[장소 탐색] {{places_raw}}
[장소 출처] {{sources_places}}

규칙:
- kind는 모임/행사/장소/무관 중 하나.
- source_url은 위 출처 목록의 url 중 그 항목을 뒷받침하는 것을 글자 그대로 복사한다. 맞는 출처가 없으면 null.
- 날짜를 모르면 null. 제주 밖이면 in_jeju=false.
- is_regular=true는 '매주', '매월', '격주'처럼 정기 일정이 검색 결과에 적혀 있을 때만. 커뮤니티·단체가 있다는 것만으로는 false.
- judgement는 한 문장으로, 사용자 프로필의 관심사와 시간(예: 평일 저녁, 매주)이 '둘 다' 맞는 정기 모임이 있는지를 쓴다.
  예: '관련 커뮤니티와 행사는 있지만, 평일 저녁에 매주 모이는 에이전트 스터디는 찾지 못했어요.'""",
    output_schema=Opportunities,
    output_key="opportunities",
    after_agent_callback=filter_opportunities,
)

# ── 4. 매칭 (참가자 MCP, 조건 완화 순서는 서버 코드가 정함) ──
participant_mcp = McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command=sys.executable,
            args=[str(HERE.parent / "participant_mcp" / "server.py")],
        ),
        timeout=30,
    ),
)

matching_agent = LlmAgent(
    name="matching",
    model=MODEL,
    description="함께할 참가자를 찾고, 부족하면 정해진 순서로 조건을 넓힌다",
    instruction=f"""너는 혼디다. 제주에서 관심사가 맞는 사람을 찾아 첫 모임을 만든다. 오늘은 {TODAY}.
사용자 프로필: {{profile}}
정리된 기회 목록(코드로 걸러진 것): {{opportunities}}

1) find_group 도구를 한 번 호출한다.
   - interests: 프로필의 관심사 그대로
   - related_interests: 그 관심사와 가까운 관심사 2~3개 (예: AI 에이전트 → 개발 스터디, 데이터 분석)
   - availability: 프로필의 가능 시간
2) 아래 형식으로 해요체로 답한다. 도구 결과에 없는 사람·숫자는 만들지 않는다.

**프로필**: 관심사 / 수준 / 지역 / 시간 / 반복 을 한 줄로
**찾아본 결과**: 기회 목록의 judgement 한 줄. 항목은 최대 3개, '제목 (종류, 날짜) — 출처: [source_title](source_url)' 형식. 항목이 0개면 '출처가 확인된 결과가 없어요'라고 쓴다.
   관심사와 시간이 모두 맞는 정기 모임(is_regular=true)이 있으면 '먼저 여기에 참여해 보는 것도 좋아요'라고 한 줄 덧붙인다.
**모을 수 있는 사람**: '사용자 포함 n명 (기준 3명)'. 참가자마다 '데모 참가자 n · 맞는 관심사 · 지역 · 오프라인/온라인 · 맞는 시간'
**판단 기록**: decisions를 순서대로 '본 것 → 한 일 → 이유' 한 줄씩
**다음 단계**: enough=true면 아래를 그대로 쓴다.
   '이 분들과 첫 모임을 만들까요? **진행**이라고 답해 주시면 이렇게 할게요.
    1) 내 Google 캘린더에서 평일 저녁 빈 시간을 찾아 참가자 시간과 맞추기 (최대 5번 시도)
    2) 매주 반복 일정 4회 만들기, 데모 참가자 초대, Google Meet 링크 추가

    데모라서 초대 메일은 보내지 않아요. 그만두려면 **취소**라고 해 주세요.'
               enough=false면 가까운 행사 1개를 안내하고 register_interest로 관심 등록을 한 뒤 그 사실을 알린다.

안전: 연락처·집 주소·차량 동승은 알려 주지 않고, 공공장소 모임만 제안한다.""",
    tools=[participant_mcp],
    output_key="match_result",
    after_tool_callback=save_group,
    after_agent_callback=mark_awaiting_approval,
)

# ── 5. 일정 조율 (Calendar MCP 읽기 + 코드로 시간 맞추기) ──────
CALENDAR_URL = "https://calendarmcp.googleapis.com/mcp/v1"


def _calendar(tools: list[str]) -> McpToolset:
    return McpToolset(
        connection_params=StreamableHTTPConnectionParams(url=CALENDAR_URL),
        header_provider=auth_header_provider,
        tool_filter=tools,
    )


TOMORROW = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
TWO_WEEKS = (datetime.date.today() + datetime.timedelta(days=15)).isoformat()

schedule_agent = LlmAgent(
    name="schedule",
    model=MODEL,
    description="내 캘린더 빈 시간과 참가자 가능 시간을 맞춘다",
    instruction=f"""오늘은 {TODAY}, 시간대는 Asia/Seoul이다. 사용자는 이미 진행을 승인했다.
1) list_calendars로 사용자의 기본(primary) 캘린더 id(이메일)를 확인한다.
2) suggest_time을 한 번 호출한다.
   attendeeEmails=[그 id], startTime="{TOMORROW}T18:00:00", endTime="{TWO_WEEKS}T22:30:00",
   durationMinutes=90, preferences={{"startHour":"18:00","endHour":"22:30","excludeWeekends":true,"pageSize":10}}
3) 결과의 빈 시간들을 시간순으로 "시작|끝" 형식(예: 2026-12-09T18:00:00|2026-12-09T22:00:00, 오프셋 없이)으로 바꿔 pick_slot에 넘긴다.
4) pick_slot 결과만 보고 해요체로 짧게 답한다. 계산을 직접 하거나 결과를 바꾸지 않는다.
   **일정 맞추기**: attempts를 '시도 n/5 · 후보 · 결과' 한 줄씩
   ok=true면 '확정: 12월 9일(수) 19:30-21:00'처럼 쓴다.
   ok=false면 '5번 안에 모두 맞는 시간을 찾지 못했어요'라고 쓰고, 가까운 후보 2개를 보여 주며 고르게 한다.""",
    tools=[_calendar(["list_calendars", "suggest_time"]), pick_slot],
    output_key="schedule_text",
)

# ── 6. 모임 설계 (캘린더 쓰기: 승인·시간·초대 대상은 코드가 강제) ──
meeting_agent = LlmAgent(
    name="meeting",
    model=MODEL,
    description="반복 일정을 만들고 데모 참가자를 초대하며 진행안과 모집글을 쓴다",
    instruction=f"""오늘은 {TODAY}. 사용자 프로필: {{profile}}
확정된 시간: {{schedule}}
모인 사람: {{group}}
찾은 기회(장소 포함): {{opportunities}}

schedule.ok가 false면 캘린더를 만들지 말고 '시간이 확정되지 않아 캘린더에는 만들지 않았어요'라고만 답한다.

schedule.ok가 true면:
1) create_meeting_event를 한 번 호출한다. 시간·반복(매주 4회)·Meet 링크·데모 초대·알림 끔은 코드가 정한다.
   summary="[혼디] (관심사) 스터디 첫 모임",
   location=찾은 기회 중 kind=장소 인 공공장소 이름이 있으면 그것, 없으면 "제주시 공공장소 (장소 확정 전)",
   description=아래 진행안을 짧게.
   결과가 waiting_user_confirmation이면 Google 확인 창은 다음 단계에서 코드가 보여 준다. 너는 그 얘기를 하지 않는다.
2) 캘린더 등록 결과(성공·실패, 링크)는 네가 쓰지 않는다. 등록 결과 카드는 다음 단계에서 코드가 실제 결과로 쓴다.
   '등록했어요', '등록하지 못했어요' 같은 말도 쓰지 않는다. 아래 두 가지만 해요체로 쓴다.
   **첫 모임 진행안** (90분): 자기소개 15분 → 각자 목표 공유 15분 → 이번 달 교재·실습 정하기 30분 → 역할(진행·기록·자료) 나누기 15분 → 다음 주 할 일 15분
   **오픈채팅 모집글**: 5줄 이내. 관심사, 요일·시간, 장소(공공장소)·온라인 병행, 대상(입문 환영)을 담는다. 연락처는 넣지 않는다.
   마지막 줄: '2주 뒤에 출석과 만족도를 여쭤보고 다음 주제를 제안할게요.'""",
    tools=[create_meeting_event],
    output_key="meeting_result",
)

# ── 루트 ─────────────────────────────────────────────────
discover = SequentialAgent(
    name="discover",
    description="프로필 → 탐색 → 정리 → 매칭, 끝에 승인을 묻는다",
    sub_agents=[profile_agent, explore_parallel, organize_agent, SearchSuggestions(name="search_suggestions"),
                matching_agent],
    before_agent_callback=reset_run_state,
)

create = SequentialAgent(
    name="create",
    description="승인 후: 일정 조율 → 모임 설계",
    sub_agents=[schedule_agent, meeting_agent, CalendarReport(name="calendar_report")],
)

root_agent = HondiRouter(
    name="hondi",
    description="혼디: 모임이 없으면 만들어 주는 제주 관심사 모임 에이전트",
    discover=discover,
    create=create,
)
