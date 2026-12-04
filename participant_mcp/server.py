# 혼디 참가자 MCP 서버 (stdio, 파일 기반)
# - 다른 사람의 실제 캘린더는 볼 수 없으므로, 참가자 관심사·가능 시간은 이 서버가 데모 데이터로 준다.
# - 조건 완화 순서와 기준 인원은 모델이 아니라 이 코드가 정한다 (find_group).
# - 실제 개인정보 없음. 화면에는 "데모 참가자"로만 보인다.
# 단독 실행 확인: python participant_mcp/server.py  (stdio로 대기하면 정상, Ctrl+C로 종료)
import json
import uuid
from pathlib import Path

from mcp.server.fastmcp import FastMCP

DATA = Path(__file__).resolve().with_name("demo_participants.json")
PARTICIPANTS: list[dict] = json.loads(DATA.read_text(encoding="utf-8"))
INTEREST_REGISTRY: list[dict] = []  # 관심 등록 (메모리, 재시작하면 사라짐)

MIN_GROUP = 3  # 기준 인원 (사용자 포함)
WEEKDAYS = ["월", "화", "수", "목", "금"]
WEEKEND = ["토", "일"]

# 가까운 관심사 (조건 완화 1단계에서 코드가 항상 더한다. 모델이 고른 것과 합친다)
RELATED = {
    "AI 에이전트": ["개발 스터디", "데이터 분석", "AI", "LLM"],
    "에이전트": ["개발 스터디", "데이터 분석", "AI", "LLM"],
    "바이브 코딩": ["개발 스터디", "앱 만들기", "웹 개발", "파이썬"],
    "코딩": ["개발 스터디", "파이썬", "웹 개발"],
    "배드민턴": ["풋살", "러닝"],
    "풋살": ["배드민턴", "러닝"],
    "영화 토론": ["독서 모임"],
    "영화": ["독서 모임"],
    "오름 트레킹": ["올레길", "러닝"],
    "오름": ["올레길", "러닝"],
    "올레": ["오름 트레킹", "러닝"],
}

mcp = FastMCP("hondi-participants")


def _code_related(interests: list[str]) -> list[str]:
    out: list[str] = []
    for w in interests:
        nw = _norm(w)
        for key, rel in RELATED.items():
            nk = _norm(key)
            if nk in nw or nw in nk:
                out += [r for r in rel if r not in out and r not in interests]
    return out


def _norm(s: str) -> str:
    return s.replace(" ", "").lower()


def _interest_hit(person: dict, wanted: list[str]) -> list[str]:
    hits = []
    for w in wanted:
        nw = _norm(w)
        for tag in person["interests"]:
            nt = _norm(tag)
            if nw and (nw in nt or nt in nw):
                hits.append(tag)
    return sorted(set(hits))


def _wanted_slots(availability: list[str]) -> tuple[list[str], str, str]:
    """'평일 저녁' 같은 말을 (요일 목록, 시작, 끝)으로 바꾼다. 모르면 평일 저녁으로 본다."""
    text = " ".join(availability)
    days = []
    if "평일" in text:
        days += WEEKDAYS
    if "주말" in text:
        days += WEEKEND
    for d in WEEKDAYS + WEEKEND:
        if f"{d}요일" in text or f"({d})" in text:
            days.append(d)
    days = sorted(set(days), key=(WEEKDAYS + WEEKEND).index) or WEEKDAYS
    if "아침" in text or "오전" in text:
        return days, "06:00", "12:00"
    if "오후" in text or "낮" in text:
        return days, "12:00", "18:00"
    return days, "18:00", "23:00"


def _time_fit(person: dict, days: list[str], start: str, end: str) -> list[dict]:
    return [s for s in person["availability"] if s["day"] in days and s["start"] < end and s["end"] > start]


def _public(person: dict, hits: list[str], slots: list[dict], online: bool) -> dict:
    return {
        "id": person["id"],
        "display_name": person["display_name"],
        "demo": True,
        "matched_interests": hits,
        "region": person["region"],
        "age_band": person["age_band"],
        "mode": "온라인" if online else "오프라인",
        "fitting_slots": [f"{s['day']} {s['start']}-{s['end']}" for s in slots],
    }


def _search(wanted: list[str], areas: list[str], days, start, end, online_areas: list[str]) -> list[dict]:
    found = []
    for p in PARTICIPANTS:
        if p["area"] not in areas:
            continue
        online = p["area"] in online_areas
        if online and not p["online_ok"]:
            continue
        hits = _interest_hit(p, wanted)
        slots = _time_fit(p, days, start, end)
        if hits and slots:
            found.append(_public(p, hits, slots, online))
    return found


@mcp.tool()
def find_group(interests: list[str], related_interests: list[str], availability: list[str],
               region: str = "제주시") -> dict:
    """사용자와 함께할 참가자를 찾는다. 기준 인원(사용자 포함 3명)에 못 미치면 정해진 순서로만 조건을 넓힌다.

    순서: 0) 같은 관심사·제주시 동지역 → 1) 가까운 관심사까지 → 2) 제주시 읍면까지 (먼 참가자는 온라인)
    → 3) 그래도 부족하면 enough=false (행사 안내와 관심 등록으로 넘어간다).

    Args:
        interests: 사용자의 관심사 (예: ["AI 에이전트", "바이브 코딩"])
        related_interests: 가까운 관심사 2~3개 (예: ["개발 스터디", "데이터 분석"])
        availability: 사용자의 가능 시간 표현 (예: ["평일 저녁"])
        region: 사용자의 지역 (현재는 제주시 기준)
    """
    days, start, end = _wanted_slots(availability)
    related = list(dict.fromkeys(_code_related(interests) + [r for r in related_interests if r not in interests]))
    city = ["제주시 동지역"]
    levels = [
        (0, interests, city, [], "같은 관심사, 제주시 동지역"),
        (1, interests + related, city, [], f"관심사를 {', '.join(related[:4])} 등 가까운 관심사까지 넓힘"),
        (2, interests + related, city + ["제주시 읍면"], ["제주시 읍면"],
         "지역을 제주시 읍면까지 넓히고 먼 참가자는 온라인 참여"),
    ]
    decisions = []
    members: list[dict] = []
    for level, wanted, areas, online_areas, label in levels:
        members = _search(wanted, areas, days, start, end, online_areas)
        count = len(members) + 1  # 사용자 포함
        enough = count >= MIN_GROUP
        decisions.append({
            "level": level,
            "observed": f"{label}: 희망자 {len(members)}명 (사용자 포함 {count}명, 기준 {MIN_GROUP}명)",
            "action": "이 조건으로 확정" if enough else "다음 단계로 조건 완화",
            "reason": "기준 인원 충족" if enough else "기준 인원 미달",
        })
        if enough:
            return {"enough": True, "level": level, "min_size": MIN_GROUP, "count_including_user": count,
                    "members": members, "decisions": decisions, "wanted_time": f"{'·'.join(days)} {start}-{end}"}
    decisions.append({"level": 3, "observed": "모든 완화 단계에서 기준 인원 미달",
                      "action": "가까운 행사를 안내하고 관심 등록", "reason": "모임을 만들 인원이 부족"})
    return {"enough": False, "level": 3, "min_size": MIN_GROUP, "count_including_user": len(members) + 1,
            "members": members, "decisions": decisions, "wanted_time": f"{'·'.join(days)} {start}-{end}"}


@mcp.tool()
def get_availability(participant_ids: list[str]) -> dict:
    """참가자들의 가능 시간대를 돌려준다 (일정 조율 단계에서 사용)."""
    out = {}
    for p in PARTICIPANTS:
        if p["id"] in participant_ids:
            out[p["id"]] = [f"{s['day']} {s['start']}-{s['end']}" for s in p["availability"]]
    return out


@mcp.tool()
def register_interest(summary: str) -> dict:
    """인원이 모자랄 때 관심 등록을 해 둔다. 비슷한 사람이 생기면 알리는 용도 (데모: 메모리 저장)."""
    rid = f"interest-{uuid.uuid4().hex[:8]}"
    INTEREST_REGISTRY.append({"id": rid, "summary": summary})
    return {"registered": True, "id": rid}


if __name__ == "__main__":
    mcp.run()
