# 혼디 루트 에이전트 (12-05 1차 점검 범위: 프로필 → 병렬 탐색 → 정리 → 매칭)
# 승인 → 일정 조율 → 모임 설계는 Calendar MCP 도구 목록을 보고 다음 단계에서 붙인다.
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

from .grounding import filter_opportunities, make_source_collector, reset_run_state
from .schemas import Opportunities, Profile

HERE = Path(__file__).resolve().parent
load_dotenv(HERE / ".env", override=True)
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
**다음 단계**: enough=true면 '이 사람들과 첫 모임을 만들까요? 진행하면 캘린더 시간을 맞춰 볼게요.'
               enough=false면 가까운 행사 1개를 안내하고 register_interest로 관심 등록을 한 뒤 그 사실을 알린다.

안전: 연락처·집 주소·차량 동승은 알려 주지 않고, 공공장소 모임만 제안한다.""",
    tools=[participant_mcp],
    output_key="match_result",
)

# ── 루트 ─────────────────────────────────────────────────
root_agent = SequentialAgent(
    name="hondi",
    description="혼디: 모임이 없으면 만들어 주는 제주 관심사 모임 에이전트",
    sub_agents=[profile_agent, explore_parallel, organize_agent, matching_agent],
    before_agent_callback=reset_run_state,
)
