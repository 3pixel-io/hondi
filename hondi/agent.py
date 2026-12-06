# 혼디 루트 에이전트
#   1턴: 프로필 → 탐색(병렬) → 정리 → 매칭 → "진행할까요?" (승인 대기)
#   2턴: 사용자가 "진행" → 일정 조율(내 빈 시간 × 참가자 시간, 최대 5회) → 모임 설계(캘린더 등록·초대·진행안)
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


from .fallback_model import FallbackGemini
from .guards import guide_if_off_topic, skip_if_off_topic
from .grounding import filter_opportunities, make_source_collector, reset_run_state
from .router import CalendarReport, HondiRouter, SearchSuggestions
from .schedule_code import CodeSchedule
from .scheduling import create_meeting_event, fill_region, finish_matching, save_group, skip_without_slot
from .schemas import Opportunities, Profile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
load_dotenv(HERE / ".env", override=True)
load_dotenv(HERE / "runtime.env", override=True)   # Agent Runtime 배포 때 넣는 설정 (deploy_agent_engine.ps1)
os.environ.setdefault("ADK_ENABLE_MCP_GRACEFUL_ERROR_HANDLING", "1")  # MCP 오류를 멈추지 않고 결과로 돌려받기
MODEL_ID = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
FALLBACK_ID = os.getenv("HONDI_FALLBACK_MODEL", "").strip()
# 429(호출 한도)·503이 나면 기다렸다가 자동으로 다시 부른다 (2초→4초…).
# 대체 모델이 있으면 3번만 기다리고 대체 모델로 넘어간다 (PRD 8절). 없으면 5번까지 기다린다.
MODEL = FallbackGemini(
    model=MODEL_ID,
    fallback_model=FALLBACK_ID,
    retry_options=types.HttpRetryOptions(attempts=3 if FALLBACK_ID else 5, initial_delay=2, max_delay=30,
                                         exp_base=2, http_status_codes=[429, 503]),
)
# HONDI_PARALLEL=0 이면 탐색 3개를 차례로 실행한다 (호출 한도가 빡빡할 때)
PARALLEL = os.getenv("HONDI_PARALLEL", "1") != "0"


def _fast_config():
    """HONDI_THINKING=low 이면 단순한 단계(프로필·정리·매칭·일정)의 모델 생각 시간을 줄인다. 비우면 기본값."""
    level = os.getenv("HONDI_THINKING", "").strip()
    if not level:
        return None
    try:
        return types.GenerateContentConfig(thinking_config=types.ThinkingConfig(thinking_level=level.upper()))
    except Exception:  # noqa: BLE001  (이 SDK에 thinking_level이 없으면 숫자 예산으로)
        try:
            return types.GenerateContentConfig(thinking_config=types.ThinkingConfig(thinking_budget=int(level)))
        except Exception:  # noqa: BLE001
            return None


FAST = _fast_config()
# 오늘 날짜는 서버 시작 때 정하지 않고, 라우터가 메시지마다 상태 today_label 에 넣는다 (서버를 며칠 켜 둬도 맞게)

# ── 1. 프로필 ─────────────────────────────────────────────
def use_profile_override(callback_context):
    """화면에서 사용자가 고친 조건이 있으면 모델을 부르지 않고 그대로 쓴다 (한 번 쓰고 비움)."""
    st = callback_context.state
    ov = st.get("profile_override")
    if not ov:
        return None
    st["profile"] = ov
    st["profile_override"] = None
    return types.Content(role="model", parts=[types.Part(text="고친 조건 그대로 다시 찾을게요.")])


profile_agent = LlmAgent(
    name="profile",
    model=MODEL,
    description="사용자 문장에서 관심사·수준·지역·시간·반복 여부를 뽑는다",
    instruction=f"""오늘은 {{today_label?}}이다. 사용자의 말에서 모임 프로필을 뽑아라.
- 사용자가 말한 것만 쓴다. 말하지 않은 값은 null 또는 빈 목록으로 두고 지어내지 않는다.
- '계속 공부하고 싶다', '매주' 같은 표현이 있으면 recurring에 '매주'를 넣는다.
- 지역이나 가능 시간이 빠졌으면 missing에 'region' / 'availability'를 넣는다.
- 바로 앞에서 혼디가 지역·시간을 물었다면, 앞선 사용자 말(관심사 등)과 이번 답을 합쳐 하나의 프로필로 만든다.""",
    output_schema=Profile,
    generate_content_config=FAST,
    output_key="profile",
    before_agent_callback=use_profile_override,
)

# ── 2. 기회 탐색 ×3 (병렬, Google 검색) ─────────────────────
def _explorer(kind: str, what: str) -> LlmAgent:
    return LlmAgent(
        name=f"explore_{kind}",
        model=MODEL,
        description=f"사용자 지역의 {what}을 Google 검색으로 찾는다",
        instruction=f"""오늘은 {{today_label?}}이다. 사용자 프로필: {{profile}}
Google 검색으로 사용자 프로필의 지역(region, 없으면 제주시)에서 이 관심사와 관련된 {what}을 찾아라. 검색어에 그 지역 이름을 넣는다.
- 한국어로 검색하고, 오늘 이후의 일정이나 지금도 운영 중인 곳을 우선한다.
- 가장 관련 있는 것 최대 5개만, 한 줄에 80자 이내로: 제목 / 날짜(있으면) / 장소 / 정기 여부 / 짧은 설명.
- 검색 결과에 없는 내용은 쓰지 않는다. 못 찾았으면 '찾지 못함'이라고만 쓴다.""",
        tools=[google_search],
        output_key=f"{kind}_raw",
        after_model_callback=make_source_collector(kind),
    )


_explorers = [
    _explorer("meetups", "정기 모임·스터디·동호회"),
    _explorer("events", "행사·해커톤·밋업·세미나"),
    _explorer("places", "이 활동으로 처음 만나기 좋은 공개된 장소(운동은 종목에 맞게: 배드민턴은 체육관·배드민턴장, 러닝은 공원·강변 코스, 풋살은 풋살장, 클라이밍은 클라이밍장. 공부면 카페·스터디카페·청년 공간·도서관, 영화·독서면 영화관·북카페·카페, 걷기면 출발 지점과 근처 카페). 무료 공간이 있으면 먼저. 술집·집은 빼고"),
]
explore_parallel = (ParallelAgent if PARALLEL else SequentialAgent)(
    name="explore",
    description="정기 모임·행사·장소를 찾는다 (기본: 동시에)",
    sub_agents=_explorers,
    before_agent_callback=skip_if_off_topic,
)

# ── 3. 정리 (분류 + 코드 필터) ─────────────────────────────
organize_agent = LlmAgent(
    name="organize",
    before_agent_callback=skip_if_off_topic,
    model=MODEL,
    description="탐색 결과를 종류별로 정리하고 정기 모임이 있는지 판단한다",
    instruction=f"""오늘은 {{today_label?}}이다. 사용자 프로필: {{profile}}
세 탐색 결과를 하나의 목록으로 정리하라.

[정기 모임 탐색] {{meetups_raw}}
[행사 탐색] {{events_raw}}
[장소 탐색] {{places_raw}}

규칙:
- 문장 끝의 [m1], [e2,e3] 같은 표시는 코드가 붙인 출처 번호다.
- kind는 모임/행사/장소/무관 중 하나. 관련 있는 것만 최대 6개.
- source_id에는 그 항목을 말하는 문장 끝에 붙은 번호 하나를 그대로 쓴다 (예: e2). 번호가 없으면 null.
- 날짜를 모르면 null. 사용자 프로필의 지역(없으면 제주시) 밖이면 in_jeju=false (필드 이름과 달리 '사용자 지역 안'이라는 뜻).
- is_regular=true는 '매주', '매월', '격주'처럼 정기 일정이 검색 결과에 적혀 있을 때만. 커뮤니티·단체가 있다는 것만으로는 false.
- judgement는 한 문장으로, 사용자 프로필의 관심사와 시간(예: 평일 저녁, 매주)이 '둘 다' 맞는 정기 모임이 있는지를 쓴다.
  예: '관련 커뮤니티와 행사는 있지만, 평일 저녁에 매주 모이는 에이전트 스터디는 찾지 못했어요.'""",
    output_schema=Opportunities,
    generate_content_config=FAST,
    output_key="opportunities",
    after_agent_callback=filter_opportunities,
)

# ── 4. 매칭 (참가자 MCP, 조건 완화 순서는 서버 코드가 정함) ──
# Agent Runtime에는 hondi 폴더만 올라가므로, 폴더 안에 복사본(배포 스크립트가 넣음)이 있으면 그것을 쓴다
_P_INSIDE = HERE / "participant_mcp" / "server.py"
PARTICIPANT_SERVER = _P_INSIDE if _P_INSIDE.exists() else HERE.parent / "participant_mcp" / "server.py"
participant_mcp = McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command=sys.executable,
            args=[str(PARTICIPANT_SERVER)],
        ),
        timeout=30,
    ),
)

matching_agent = LlmAgent(
    name="matching",
    model=MODEL,
    description="함께할 참가자를 찾고, 부족하면 정해진 순서로 조건을 넓힌다",
    instruction=f"""너는 혼디다. 사용자 지역에서 관심사가 맞는 사람을 찾아 첫 모임을 만든다 (시범 지역: 제주). 오늘은 {{today_label?}}.
사용자 프로필: {{profile}}
정리된 기회 목록(코드로 걸러진 것): {{opportunities}}

1) find_group 도구를 한 번 호출한다.
   - interests: 프로필의 관심사 그대로
   - related_interests: 그 관심사와 가까운 관심사 2~3개 (예: AI 에이전트 → 개발 스터디, 데이터 분석)
   - availability: 프로필의 가능 시간
2) 답은 해요체로 3줄 이내로 짧게 쓴다. 기회 목록·참가자·판단 기록은 화면 카드가 보여 주므로 다시 쓰지 않는다.
   enough=true면: '사용자 포함 n명이 모였어요. 지금 열려면 **진행**(내 캘린더에 일정을 만들어요. 회차마다 진행자는 혼디가 랜덤으로 돌아가며 정해요), 열지 않고 기다리려면 **대기할래요**, 그만두려면 **취소**라고 해 주세요.'
   enough=false면: 기회 목록에서 가까운 행사 1개를 '제목 (날짜) — 출처: source_title'로 안내하고, register_interest로 관심 등록을 한 뒤 그 사실을 한 줄로 알린다.
   도구 결과에 없는 사람·숫자는 만들지 않는다.

안전: 연락처·집 주소·차량 동승은 알려 주지 않고, 누구나 드나드는 공개된 장소(카페·도서관·체육관 등) 모임만 제안한다.""",
    tools=[participant_mcp],
    output_key="match_result",
    generate_content_config=FAST,
    before_tool_callback=fill_region,
    after_tool_callback=save_group,
    before_agent_callback=guide_if_off_topic,
    after_agent_callback=finish_matching,   # 모델이 도구를 글로만 쓰고 끝내도 코드가 대신 모은다
)

# ── 5. 일정 조율: 코드가 Calendar MCP로 빈 시간을 읽어 맞춘다 (hondi/schedule_code.py, 모델 없음) ──


# ── F-05: 모임 진행 Skill (hondi/skills/meetup-plan/SKILL.md) ──
# 진행안·모집글 규칙을 지시문에서 떼어 Skill 파일로 둔다. 규칙을 바꿀 때 코드 대신 SKILL.md만 고친다.
def load_skill(name: str) -> tuple[str, str]:
    text = (HERE / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    body = text.split("---", 2)[2] if text.startswith("---") else text
    # ADK 지시문에서 중괄호는 상태 값 자리라서 Skill 본문에는 쓰지 않는다
    return name, body.strip().replace("{", "(").replace("}", ")")


SKILL_NAME, SKILL_BODY = load_skill("meetup-plan")

# ── 6. 모임 설계 (캘린더 쓰기: 승인·시간·초대 대상은 코드가 강제) ──
meeting_agent = LlmAgent(
    name="meeting",
    model=MODEL,
    description="반복 일정을 만들고 데모 참가자를 초대하며 진행안과 모집글을 쓴다",
    instruction=f"""오늘은 {{today_label?}}. 사용자 프로필: {{profile}}
확정된 시간: {{schedule}}
모인 사람: {{group}}
활동 종류(코드가 정함): {{activity_kind?}} / 맞는 장소 종류: {{venue_hint?}} / 온라인: {{online_note?}}
장소는 반드시 '맞는 장소 종류'에서 고른다. 맞는 곳을 못 찾았으면 '장소는 같이 정해요'라고 쓴다.
모인 사람들의 가운데 동네(코드가 계산): {{meet_area?}} / 그 동네에서 가장 가까운 찾은 장소: {{venue_pick?}}
가장 가까운 찾은 장소가 있으면 그곳을 location으로 쓴다.
회차별 진행자(코드가 랜덤 배정): {{rotation?}} — 진행안 마지막 단계는 '다음 회차 진행자(위 순서) 확인'으로 쓴다.
찾은 기회(장소 포함): {{opportunities}}

schedule.ok가 false면 캘린더를 만들지 말고 '시간이 확정되지 않아 캘린더에는 만들지 않았어요'라고만 답한다.

schedule.ok가 true면:
1) create_meeting_event를 한 번 호출한다. 시간·반복(매주 4회)·Meet 링크·데모 초대·알림 끔은 코드가 정한다.
   summary="[혼디] (관심사) 첫 모임" (스터디가 아니면 '스터디'라고 쓰지 않는다),
   location=찾은 기회 중 kind=장소 이고 '맞는 장소 종류'에 드는 공개된 장소 이름 (무료 공간이 있으면 그곳 먼저, 없으면 카페·영화관 등). 맞는 곳이 없으면 "장소 확정 전",
   description=아래 진행안 한 줄.
   결과가 waiting_user_confirmation이면 Google 확인 창은 다음 단계에서 코드가 보여 준다. 너는 그 얘기를 하지 않는다.
2) 캘린더 등록 결과(성공·실패, 링크)는 네가 쓰지 않는다. 등록 결과 카드는 다음 단계에서 코드가 실제 결과로 쓴다.
   '등록했어요', '등록하지 못했어요' 같은 말도 쓰지 않는다.
   아래 '모임 진행 Skill'의 출력 형식 그대로 **첫 모임은 이렇게 해요 (초안)**과 **모임 모집글** 두 가지만 쓴다. 진행안은 주제에 맞게 구체적으로.
   모인 사람 중 mode가 '온라인'인 사람이 없으면 온라인 참여를 적지 않는다.

=== 모임 진행 Skill: {SKILL_NAME} ===
{SKILL_BODY}
=== Skill 끝 ===""",
    tools=[create_meeting_event],
    before_agent_callback=skip_without_slot,
    output_key="meeting_result",
)

# ── 루트 ─────────────────────────────────────────────────
discover = SequentialAgent(
    name="discover",
    description="프로필 → 탐색 → 정리 → 매칭, 끝에 승인을 묻는다",
    sub_agents=[profile_agent, explore_parallel, organize_agent, SearchSuggestions(name="search_suggestions", before_agent_callback=skip_if_off_topic),
                matching_agent],
    before_agent_callback=reset_run_state,
)

create = SequentialAgent(
    name="create",
    description="승인 후: 일정 조율 → 모임 설계",
    sub_agents=[CodeSchedule(name="schedule"), meeting_agent,
                CalendarReport(name="calendar_report")],
)

root_agent = HondiRouter(
    name="hondi",
    description="혼디: 같이 할 사람이 없을 때 모임을 만들어 주는 관심사 모임 에이전트 (시범: 제주)",
    discover=discover,
    create=create,
)
