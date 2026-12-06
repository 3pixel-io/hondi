# 예외 경로 (PRD 11절)를 코드로 지킨다.
#  - 안전 요청(연락처·집 주소·차량 동승): 모델에 묻지 않고 바로 거절한다 (검색도 하지 않음).
#  - 관계없는 요청: 프로필에서 관심사가 하나도 안 나오면 검색·매칭을 건너뛰고 혼디가 하는 일을 안내한다.
#  - 빠진 값 (F-01): 지역·가능 시간이 빠졌으면 검색 전에 '한 번만' 되묻는다. 다시 답해도 빠졌으면 기본값(제주시, 평일 저녁)으로 진행.
import re

from google.genai import types

SAFETY = re.compile(r"연락처|전화\s*번호|휴대폰\s*번호|핸드폰\s*번호|폰\s*번호|카톡\s*아이디|카카오톡\s*아이디|"
                    r"집\s*주소|사는\s*곳|어디\s*살|태워|동승|카풀|픽업|데리러")
SAFETY_REPLY = ("참가자의 연락처나 집 주소는 알려 드릴 수 없고, 차량 동승도 연결하지 않아요. "
                "혼디는 카페·도서관·체육관처럼 누구나 드나드는 공개된 장소에서 만나는 모임만 만들어요. "
                "모임이 만들어지면 Google 캘린더 초대와 Meet 링크로 서로 연락할 수 있어요.")
GUIDE_REPLY = ("혼디는 같이 할 사람이 없을 때 관심사가 맞는 사람을 찾아 첫 모임을 만들어 드려요. "
               "관심사·지역·시간을 알려 주세요. 예: '제주시에서 평일 저녁에 배드민턴 같이 칠 사람 찾고 싶어요'")


def is_safety_request(text: str) -> bool:
    return bool(SAFETY.search(text or ""))


ASK_TEXT = {
    "region": "어느 지역에서 만나면 좋을까요? (예: 제주시, 애월읍, 인천 부평구)",
    "availability": "언제 시간이 되세요? (예: 평일 저녁, 주말 오전)",
}


def _off_topic(state) -> bool:
    profile = state.get("profile") or {}
    return isinstance(profile, dict) and not profile.get("interests")


def _missing(state) -> list[str]:
    profile = state.get("profile") or {}
    if not isinstance(profile, dict):
        return []
    out = [m for m in profile.get("missing") or [] if m in ASK_TEXT]
    # 모델이 missing을 빠뜨려도 값이 비어 있으면 빠진 것으로 본다
    if not profile.get("region") and "region" not in out:
        out.append("region")
    if not profile.get("availability") and "availability" not in out:
        out.append("availability")
    return out


def _need_ask(state) -> bool:
    return not _off_topic(state) and bool(_missing(state)) and not state.get("asked_missing")


def skip_if_off_topic(callback_context):
    """탐색·정리·검색 추천의 before_agent_callback: 관심사가 없거나, 빠진 값을 물어야 하면 조용히 건너뛴다."""
    st = callback_context.state
    if _need_ask(st):
        st["asking"] = True  # 화면: 기회·매칭 카드 대신 질문 카드
    if _off_topic(st) or _need_ask(st):
        return types.Content(role="model", parts=[types.Part(text="")])
    return None


def ask_text(missing: list[str]) -> str:
    lines = ["좋아요, 같이 할 사람을 찾아볼게요. 그 전에 " + ("두 가지만" if len(missing) > 1 else "하나만") + " 알려 주세요."]
    lines += [f"- {ASK_TEXT[m]}" for m in missing]
    return "\n".join(lines)


def guide_if_off_topic(callback_context):
    """매칭의 before_agent_callback: 관심사가 없으면 안내, 빠진 값이 있으면 한 번만 되묻는다."""
    st = callback_context.state
    if _off_topic(st):
        st["phase"] = "discover"
        st["off_topic"] = True
        return types.Content(role="model", parts=[types.Part(text=GUIDE_REPLY)])
    if _need_ask(st):
        st["phase"] = "discover"
        st["asking"] = True
        st["asked_missing"] = True  # 다음 답에서도 빠졌으면 다시 묻지 않고 기본값으로 진행
        return types.Content(role="model", parts=[types.Part(text=ask_text(_missing(st)))])
    st["asked_missing"] = False  # 이번 요청은 끝까지 진행 → 다음 새 요청에서는 다시 물을 수 있음
    return None
