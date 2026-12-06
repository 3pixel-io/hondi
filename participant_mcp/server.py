# 혼디 참가자 MCP 서버 (stdio, 파일 기반)
# - 다른 사람의 실제 캘린더는 볼 수 없으므로, 참가자 관심사·가능 시간은 이 서버가 데모 데이터로 준다.
# - 조건 완화 순서와 기준 인원은 모델이 아니라 이 코드가 정한다 (find_group).
# - 실제 개인정보 없음. 화면에는 "가상 참가자"로만 보인다. 지역: 제주(시범 8+4명), 서울 5, 부산 5, 인천 4.
# 단독 실행 확인: python participant_mcp/server.py  (stdio로 대기하면 정상, Ctrl+C로 종료)
import datetime
import json
import os
import tempfile
import uuid
from pathlib import Path

try:   # mcp 1.x (requirements.txt는 1.x로 고정)
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:   # mcp 2.x에서는 FastMCP가 MCPServer로 이름이 바뀜
    from mcp.server import MCPServer as FastMCP

DATA = Path(__file__).resolve().with_name("demo_participants.json")
PARTICIPANTS: list[dict] = json.loads(DATA.read_text(encoding="utf-8"))
INTEREST_REGISTRY: list[dict] = []  # 관심 등록 (메모리, 재시작하면 사라짐)

MIN_GROUP = 3  # 기준 인원 (사용자 포함)
# 둘이서도 할 수 있는 활동은 기준 인원을 2명으로 둔다 (코드가 정함, 모델이 바꾸지 않음)
PAIR_OK = {"배드민턴": 2, "테니스": 2, "탁구": 2, "스쿼시": 2, "클라이밍": 2, "러닝": 2}


# 직접 모여야 하는 활동: 지역을 넓혀도 '온라인 참여'로 넣지 않는다 (운동·걷기)
OFFLINE_ONLY = ("배드민턴", "테니스", "탁구", "스쿼시", "클라이밍", "러닝", "풋살", "축구", "농구", "수영",
                "오름", "올레", "등산", "트레킹", "걷기", "산책", "둘레길", "플로깅")


def offline_only(interests: list[str]) -> bool:
    return any(k in i for i in interests for k in OFFLINE_ONLY)


def min_group(interests: list[str]) -> int:
    """관심사에 맞는 기준 인원. 둘이 가능한 활동이 하나라도 있으면 2명, 아니면 3명."""
    sizes = [PAIR_OK[i] for i in interests if i in PAIR_OK]
    return min(sizes) if sizes else MIN_GROUP


# 최대 인원 (사용자 포함). 처음 만나는 자리라 너무 많으면 장소·진행이 어렵다. 넘치면 잘 맞는 사람부터 고르고 나머지는 다음 모임 대기
MAX_GROUP = 6
MAX_BY_ACTIVITY = [
    (("배드민턴", "테니스", "탁구", "스쿼시"), 4),
    (("풋살", "축구"), 10),
    (("러닝", "산책", "둘레길", "등산", "걷기", "오름", "올레", "트레킹", "플로깅"), 8),
]


def max_group(interests: list[str]) -> int:
    for words, n in MAX_BY_ACTIVITY:
        if any(w in i for i in interests for w in words):
            return n
    return MAX_GROUP


def _cap(members: list[dict], limit: int) -> tuple[list[dict], int]:
    """사용자 포함 limit명까지. 관심사가 많이 겹치고, 직접 오는(오프라인) 사람부터 고른다."""
    room = max(0, limit - 1)
    ranked = sorted(members, key=lambda m: (not m.get("wait_id"), -len(m.get("matched_interests", [])), m.get("mode") == "온라인", m.get("id", "")))
    return ranked[:room], max(0, len(ranked) - room)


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
    "산책": ["둘레길", "등산", "걷기"],
    "둘레길": ["산책", "등산", "걷기"],
    "등산": ["산책", "둘레길", "걷기"],
    "독서": ["영화 토론"],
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


# 실제 대기자: 웹 서버가 쓰는 대기 목록 파일을 같이 읽는다 (hondi/meetings.py 와 같은 위치)
WAIT_FILE = Path(os.getenv("HONDI_STATE_DIR") or Path(tempfile.gettempdir()) / "hondi") / "waitlist.json"


def _waiters(exclude_owner: str = "") -> list[dict]:
    """대기 중인 실제 이용자를 참가자와 같은 모양으로 바꾼다. 자기 자신(같은 기기)·이미 초대된 사람·대기 기한이 지난 사람은 뺀다."""
    try:
        data = json.loads(WAIT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    # 대기 기한 (hondi/meetings.py 의 WAIT_DAYS 와 같은 값, 한국 시간)
    kst = datetime.timezone(datetime.timedelta(hours=9))
    stale = (datetime.datetime.now(kst) - datetime.timedelta(days=int(os.getenv("HONDI_WAIT_DAYS") or 7))).strftime("%Y-%m-%d %H:%M")
    for w in data.values():
        if w.get("status") != "waiting" or w.get("channel") == "ge" or (exclude_owner and w.get("owner") == exclude_owner) or \
                (w.get("touched") or w.get("created") or "9999") < stale:   # 대기 기한이 지난 사람은 매칭하지 않음
            continue
        city = city_of(w.get("region", ""))
        if not city:
            continue
        days, start, end = _wanted_slots(w.get("availability") or [])
        out.append({"id": f"wait-{w['id']}", "wait_id": w["id"], "display_name": f"먼저 기다린 이용자 {w.get('no', '')}".strip(),
                    "interests": w.get("interests") or [], "level": "", "region": w.get("region", ""),
                    "area": REGIONS[city]["core"], "city": city, "age_band": "", "online_ok": not offline_only(w.get("interests") or []),
                    "availability": [{"day": d, "start": start, "end": end} for d in days]})
    return out


def _search(wanted: list[str], areas: list[str], days, start, end, online_areas: list[str], pool=None) -> list[dict]:
    found = []
    for p in (pool if pool is not None else PARTICIPANTS):
        if p["area"] not in areas:
            continue
        online = p["area"] in online_areas
        if online and not p["online_ok"]:
            continue
        hits = _interest_hit(p, wanted)
        slots = _time_fit(p, days, start, end)
        if hits and slots:
            pub = _public(p, hits, slots, online)
            if p.get("wait_id"):   # 실제 대기자 표시 (먼저 기다린 사람을 앞에)
                pub["wait_id"] = p["wait_id"]
                pub["demo"] = False
            found.append(pub)
    return found


# 가상 참가자가 있는 지역 (지역 설정). 시범 지역은 제주, 확장 예시로 3대 도시 서울·부산·인천.
# core: 1차로 찾는 생활권, outer: 넓힐 때 더하는 곳 (먼 참가자는 온라인 가능한 활동만 온라인으로)
REGIONS = {
    "제주": {"words": ("제주", "애월", "조천", "한림", "구좌", "한경", "추자", "우도", "서귀포", "성산", "표선", "남원", "안덕", "대정"),
            "core": "제주시 동지역", "outer": "제주시 읍면"},
    "서울": {"words": ("서울", "마포", "성동", "종로", "강남", "서초", "송파", "노원", "은평", "홍대", "성수", "용산", "관악"),
            "core": "서울 도심", "outer": "서울 외곽"},
    "부산": {"words": ("부산", "해운대", "서면", "수영구", "사하", "기장", "광안", "남포", "동래"),
            "core": "부산 도심", "outer": "부산 외곽"},
    "인천": {"words": ("인천", "송도", "부평", "연수", "남동", "구월", "미추홀", "청라", "계양", "영종", "강화"),
            "core": "인천 도심", "outer": "인천 외곽"},
}
PILOT_WORDS = REGIONS["제주"]["words"]


def city_of(region: str) -> str:
    """사용자 지역 → 참가자가 있는 지역 이름. 모르면(빈 값) 시범 지역 제주, 목록에 없으면 빈 문자열."""
    r = (region or "").strip()
    if not r:
        return "제주"
    for city, cfg in REGIONS.items():
        if any(w in r for w in cfg["words"]):
            return city
    return ""


def is_pilot(region: str) -> bool:
    """가상 참가자가 있는 지역인가 (제주·서울·부산·인천). 지역을 모르면 제주로 본다."""
    return bool(city_of(region))


@mcp.tool()
def find_group(interests: list[str], related_interests: list[str], availability: list[str],
               region: str = "제주시", exclude: str = "") -> dict:
    """사용자와 함께할 참가자를 찾는다. 기준 인원(사용자 포함 3명)에 못 미치면 정해진 순서로만 조건을 넓힌다.

    순서: 0) 같은 관심사·제주시 동지역 → 1) 가까운 관심사까지 → 2) 제주시 읍면까지 (먼 참가자는 온라인)
    → 3) 그래도 부족하면 enough=false (행사 안내와 관심 등록으로 넘어간다).

    Args:
        interests: 사용자의 관심사 (예: ["AI 에이전트", "바이브 코딩"])
        related_interests: 가까운 관심사 2~3개 (예: ["개발 스터디", "데이터 분석"])
        availability: 사용자의 가능 시간 표현 (예: ["평일 저녁"])
        region: 사용자의 지역. 참가자가 있는 지역(제주·서울·부산·인천)이 아니면 바로 enough=false
        exclude: 지금 사람의 기기 번호 (자기 자신의 대기와 매칭하지 않게, 코드가 넣음)
    """
    min_size = min_group(interests)
    max_size = max_group(interests)
    offline = offline_only(interests)
    if not is_pilot(region):
        return {"enough": False, "level": 0, "min_size": min_size, "offline_only": offline, "count_including_user": 1,
                "members": [], "pilot": False, "region": region,
                "decisions": [{"level": 0, "observed": f"{region}에는 아직 함께할 참가자가 없어요 (참가자가 있는 지역: {'·'.join(REGIONS)})",
                               "action": "가까운 행사 안내 + 관심 등록", "reason": "시범 지역 밖"}],
                "wanted_time": ""}
    days, start, end = _wanted_slots(availability)
    related = list(dict.fromkeys(_code_related(interests) + [r for r in related_interests if r not in interests]))
    pool = PARTICIPANTS + [w for w in _waiters(exclude) if w["city"] == city_of(region)]
    cfg = REGIONS[city_of(region)]
    core, outer = cfg["core"], cfg["outer"]
    city = [core]
    levels = [
        (0, interests, city, [], f"같은 관심사, {core}"),
        (1, interests + related, city, [], f"관심사를 {', '.join(related[:4])} 등 가까운 관심사까지 넓힘"),
        (2, interests + related, city + [outer], [] if offline else [outer],
         f"지역을 {outer}까지 넓힘 (직접 모이는 활동이라 온라인 참여 없음)" if offline
         else f"지역을 {outer}까지 넓히고 먼 참가자는 온라인 참여"),
    ]
    decisions = []
    members: list[dict] = []
    for level, wanted, areas, online_areas, label in levels:
        members = _search(wanted, areas, days, start, end, online_areas, pool)
        count = len(members) + 1  # 사용자 포함
        enough = count >= min_size
        decisions.append({
            "level": level,
            "observed": f"{label}: 희망자 {len(members)}명 (사용자 포함 {count}명, 기준 {min_size}명)",
            "action": "이 조건으로 확정" if enough else "다음 단계로 조건 완화",
            "reason": "기준 인원 충족" if enough else "기준 인원 미달",
        })
        if enough:
            members, extra = _cap(members, max_size)
            if extra:
                decisions.append({"level": level, "observed": f"희망자가 많아 {max_size}명(나 포함)까지 잘 맞는 순서로 골랐어요. {extra}명은 다음 모임 대기",
                                  "action": "최대 인원으로 자름", "reason": "처음 만나는 자리는 작게"})
            return {"enough": True, "level": level, "min_size": min_size, "max_size": max_size, "waiting_more": extra,
                    "offline_only": offline, "count_including_user": len(members) + 1,
                    "members": members, "decisions": decisions, "wanted_time": f"{'·'.join(days)} {start}-{end}"}
    decisions.append({"level": 3, "observed": "모든 완화 단계에서 기준 인원 미달",
                      "action": "가까운 행사를 안내하고 관심 등록", "reason": "모임을 만들 인원이 부족"})
    return {"enough": False, "level": 3, "min_size": min_size, "offline_only": offline, "count_including_user": len(members) + 1,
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
