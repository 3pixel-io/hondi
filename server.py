# 혼디 웹 앱 서버 (Cloud Run에서 실행)
# - 혼디 에이전트(hondi/agent.py)를 그대로 쓰고, 화면(web/)과 작은 API만 얹는다.
# - 누구나: 데모 문장 → 검색 → 매칭까지.
# - 캘린더 단계("진행"부터: 일정 맞추기, Google 확인, 캘린더 등록)도 열려 있고, 대신 등록 시작을 접속 주소별·전체로 제한한다.
#   (입장 코드는 없앴다. 시연은 영상으로 찍으므로 다시 찍기를 고려해 한도를 넉넉히, 환경 변수로 조절)
# 로컬 실행: uvicorn server:app --port 8080  → http://localhost:8080
import asyncio
import collections
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from google.adk.events import Event, EventActions
from google.adk.runners import InMemoryRunner
from google.genai import types
from pydantic import BaseModel, Field

from hondi.agent import root_agent  # hondi/.env 도 여기서 읽힌다
from hondi.router import APPROVE_WORDS, CANCEL_WORDS, RETRY_WORDS
from hondi.meetings import cancel_wait, list_waits
from hondi import meetings as open_meetings

APP_NAME = "hondi"
USER_ID = "web"
WEB_DIR = Path(__file__).resolve().parent / "web"
MAX_TEXT = 500
PARTIAL_AFTER = {"profile", "search_suggestions", "matching", "schedule"}

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("hondi")
runner = InMemoryRunner(agent=root_agent, app_name=APP_NAME)
MAX_RUNNING = 2
busy = asyncio.Semaphore(MAX_RUNNING)  # 동시에 도는 실행 수 제한 (Gemini 호출 한도 보호)
queue = {"running": 0, "waiting": 0}   # 대기 안내용 숫자

# ── 오래된 대화 정리 (대화는 메모리에 있으므로 공개 배포 중 쌓이지 않게) ──
IDLE_SEC = int(os.getenv("HONDI_SESSION_IDLE_SEC", "3600"))
_last_used: dict[str, float] = {}
_last_sweep = {"at": 0.0}


async def _sweep_sessions() -> None:
    """IDLE_SEC 넘게 안 쓴 대화를 지운다. 5분에 한 번만 돈다."""
    now = time.monotonic()
    if now - _last_sweep["at"] < 300:
        return
    _last_sweep["at"] = now
    old = [sid for sid, t in _last_used.items() if now - t > IDLE_SEC]
    for sid in old:
        _last_used.pop(sid, None)
        try:
            await runner.session_service.delete_session(app_name=APP_NAME, user_id=USER_ID, session_id=sid)
        except Exception:  # noqa: BLE001 - 이미 없으면 그대로 둔다
            pass
    if old:
        log.info(f"[session] 오래된 대화 {len(old)}개 정리 (남은 대화 {len(_last_used)}개)")


# ── 호출 제한 (공개 배포 보호) ────────────────────────────────
# 누구나 쓸 수 있어서 Gemini 할당량·비용이 바닥나지 않게, 검색이 도는 메시지 수와 캘린더 등록 시작 수를
# '접속 주소별'과 '서버 전체'로 제한한다.
def _limit(name: str, default: str) -> tuple[int, float]:
    n, sec = os.getenv(name, default).split("/")
    return int(n), float(sec)


IP_LIMIT = _limit("HONDI_IP_LIMIT", "40/600")          # 접속 주소 하나: 10분에 40번 (영상 다시 찍기·행사장 공용 와이파이 고려)
GLOBAL_LIMIT = _limit("HONDI_GLOBAL_LIMIT", "60/600")  # 서버 전체: 10분에 60번
CAL_IP_LIMIT = _limit("HONDI_CAL_IP_LIMIT", "6/600")       # 접속 주소 하나당 10분에 캘린더 등록 시작 6번
CAL_GLOBAL_LIMIT = _limit("HONDI_CAL_GLOBAL_LIMIT", "30/600")  # 서버 전체: 10분에 30번
SESSION_LIMIT = _limit("HONDI_SESSION_LIMIT", "60/600")  # 대화 만들기: 접속 주소 하나당 10분에 60번
_hits: dict[str, collections.deque] = {}


def _allow(key: str, limit: tuple[int, float]) -> float:
    """허용이면 0, 막히면 몇 초 뒤에 다시 되는지."""
    n, window = limit
    now = time.monotonic()
    q = _hits.setdefault(key, collections.deque())
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= n:
        return max(1.0, window - (now - q[0]))
    q.append(now)
    if len(_hits) > 5000:  # 오래된 주소 정리
        for k in [k for k, v in _hits.items() if not v]:
            _hits.pop(k, None)
    return 0.0


def _owner(request: Request) -> str:
    """브라우저가 만든 기기 번호 (로그인이 없는 MVP에서 '같은 사람'을 구분). 형식이 이상하면 빈 값."""
    v = (request.headers.get("x-hondi-client") or "").strip()
    return v if re.fullmatch(r"[A-Za-z0-9-]{8,40}", v) else ""


def _client_ip(request: Request) -> str:
    # uvicorn --proxy-headers 로 Cloud Run 앞단이 넘긴 실제 접속 주소. 주소를 꾸며 피해도 서버 전체 제한은 남는다.
    return (request.client.host if request.client else "") or "unknown"


def _too_many(wait: float) -> JSONResponse:
    minutes = max(1, round(wait / 60))
    return JSONResponse({"error": "rate", "message": f"지금 사용하는 분이 많아요. 약 {minutes}분 뒤에 다시 시도해 주세요."},
                        status_code=429, headers={"Retry-After": str(int(wait))})
app = FastAPI(title="혼디", docs_url=None, redoc_url=None, openapi_url=None)


class MessageIn(BaseModel):
    session_id: str = Field(max_length=64)
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    profile: Optional[dict] = None   # '이렇게 이해했어요' 카드에서 사용자가 고친 조건 (있으면 모델이 다시 뽑지 않음)


def _clean_profile(raw: dict, old: dict) -> Optional[dict]:
    """화면에서 고친 조건을 정리한다: 글자 수·개수 제한, 빈 관심사면 받지 않음. 고치지 않은 항목(목표 등)은 예전 값 유지."""
    def words(v, n, size=20):
        return [str(x).strip()[:size] for x in (v if isinstance(v, list) else []) if str(x).strip()][:n]
    interests = words(raw.get("interests"), 5)
    if not interests:
        return None
    region = str(raw.get("region") or "").strip()[:20] or None
    avail = words(raw.get("availability"), 3)
    prof = {**(old or {}), "interests": interests, "region": region, "availability": avail,
            "recurring": (str(raw.get("recurring") or "").strip()[:10] or None),
            "level": (str(raw.get("level") or "").strip()[:10] or None)}
    prof["missing"] = [k for k, v in (("region", region), ("availability", avail)) if not v]
    prof["edited"] = True
    return prof


def _calendar_step(phase: Optional[str], text: str) -> bool:
    """캘린더를 건드리는 단계로 넘어가는 메시지인지 (router.py와 같은 기준)."""
    t = text.strip().lower()
    if phase == "awaiting_google":
        return True
    if phase == "choose_slot" and not any(w in t for w in CANCEL_WORDS):
        return True
    if phase == "awaiting_approval" and len(t) <= 20 and any(w in t for w in APPROVE_WORDS):
        return True
    if phase == "create_failed" and len(t) <= 20 and any(w in t for w in RETRY_WORDS):
        return True
    return False


def _view(st: dict) -> dict:
    """화면에 필요한 것만 골라 보낸다 (Google 요청 상태값·토큰 같은 내부 값은 보내지 않음)."""
    opp = st.get("opportunities") or {}
    group = st.get("group") or {}
    sch = st.get("schedule") or {}
    pending = st.get("pending_google") or {}
    widgets = list(dict.fromkeys(st.get("search_widgets") or []))[:3]
    return {
        "phase": st.get("phase"),
        "off_topic": bool(st.get("off_topic")),
        "asking": bool(st.get("asking")),
        "interest_registered": bool(st.get("interest_registered")),
        "profile": st.get("profile") or {},
        "opportunities": {
            "items": opp.get("items", []) if isinstance(opp, dict) else [],
            "judgement": opp.get("judgement", "") if isinstance(opp, dict) else "",
            "regular_meetup_count": opp.get("regular_meetup_count", 0) if isinstance(opp, dict) else 0,
        },
        "search_queries": (st.get("search_queries") or [])[:6],
        "search_widgets": widgets,
        "group": {**{k: group.get(k) for k in ("enough", "count_including_user", "min_size", "max_size", "waiting_more", "decisions", "level")},
                  # 실제 대기자의 대기 번호는 화면으로 보내지 않는다 (남의 대기를 건드리지 못하게)
                  "members": [{k: v for k, v in x.items() if k not in ("wait_id", "id")} if x.get("wait_id") else x
                              for x in group.get("members")] if group.get("members") is not None else None},
        "schedule": {k: sch.get(k) for k in ("ok", "start", "end", "weekday", "attempts", "max_tries", "candidates",
                                                "chosen_by_user", "misfit")},
        "google": {k: pending.get(k) for k in ("question", "message", "choices")} if pending else None,
        "calendar_event": st.get("calendar_event") or {},
        "meet_area": st.get("meet_area") or {},
        "rotation": st.get("rotation") or [],
        "target_size": st.get("target_size") or 0,
        "open_meeting_id": st.get("open_meeting_id") or "",
        "role": st.get("role") or "",
        "waitlist_entry": st.get("waitlist_entry") or {},
        "open_match": st.get("open_match") or {},
        "joined_meeting": st.get("joined_meeting") or {},
        "venue_pick": st.get("venue_pick") or {},
    }


async def _session(session_id: str):
    return await runner.session_service.get_session(app_name=APP_NAME, user_id=USER_ID, session_id=session_id)


@app.get("/api/health")
async def health():
    return {"ok": True}


TOKEN_FILE = Path(__file__).resolve().parent / ".secrets" / "workspace_token.json"
PARTICIPANTS_FILE = Path(__file__).resolve().parent / "participant_mcp" / "demo_participants.json"

# 메인 화면 '같이 해 볼 만한 제주 활동' 카드. 특정 행사가 아니라 주제만 둔다
# (실제 행사는 누른 뒤 Google 검색으로 찾는다. 검색 결과는 저장·캐시하지 않는 약관 때문).
ACTIVITIES = [
    {"id": "ai", "icon": "code", "title": "AI · 바이브 코딩", "sub": "평일 저녁 스터디",
     "keys": ["AI 에이전트", "바이브 코딩", "LLM", "AI", "개발 스터디", "데이터 분석", "파이썬", "웹 개발", "앱 만들기"],
     "text": "이번 AI 캠프 끝나도 에이전트와 바이브 코딩 공부를 계속하고 싶은데 제주엔 같이 할 사람이 없어요. 제주시, 평일 저녁 돼요.",
     "text_any": "AI 에이전트와 바이브 코딩 공부를 같이 할 사람이 주변에 없어요. {r}, 평일 저녁 돼요."},
    {"id": "oreum", "icon": "hiking", "title": "오름 · 올레길", "sub": "주말 오전 걷기",
     "keys": ["오름 트레킹", "올레길", "등산", "산책", "둘레길", "걷기"],
     "text": "주말 오전에 오름이나 올레길 같이 걸을 사람을 찾고 있어요. 제주시 쪽이면 좋아요.",
     "title_any": "산책 · 둘레길", "text_any": "주말 오전에 {r} 근처 산이나 둘레길 같이 걸을 사람을 찾고 있어요."},
    {"id": "sports", "icon": "sports_tennis", "title": "배드민턴", "sub": "평일 저녁 운동",
     "keys": ["배드민턴"],
     "text": "제주시에서 평일 저녁에 배드민턴 같이 칠 사람을 찾고 있어요. 입문이에요.",
     "text_any": "{r}에서 평일 저녁에 배드민턴 같이 칠 사람을 찾고 있어요. 입문이에요."},
    {"id": "movie", "icon": "movie", "title": "영화 · 독서 토론", "sub": "주말 이야기 모임",
     "keys": ["영화 토론", "독서 모임", "영화"],
     "text": "독립영화 보고 이야기 나눌 사람이 있으면 좋겠어요. 애월 쪽, 주말 괜찮아요.",
     "text_any": "독립영화 보고 이야기 나눌 사람이 있으면 좋겠어요. {r}, 주말 괜찮아요."},
]


def _city_of(region: str) -> str:
    """참가자 MCP 서버와 같은 지역 규칙(REGIONS)을 쓴다."""
    import importlib.util  # noqa: PLC0415
    global _PSERVER
    if _PSERVER is None:
        spec = importlib.util.spec_from_file_location("hondi_participants", PARTICIPANTS_FILE.parent / "server.py")
        _PSERVER = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_PSERVER)
    return _PSERVER.city_of(region)


_PSERVER = None


@app.get("/api/activities")
async def activities(region: str = ""):
    """주제별로 그 지역에서 관심 있는 가상 참가자 수를 코드가 센다 (이름·연락처는 보내지 않음).
    served=false면 그 지역에는 아직 참가자가 없다 (검색과 관심 등록까지)."""
    region = region[:20]
    try:
        city = _city_of(region)
    except Exception:  # noqa: BLE001
        city = "제주" if not region or "제주" in region else ""
    try:
        data = json.loads(PARTICIPANTS_FILE.read_text(encoding="utf-8"))
        people = data if isinstance(data, list) else data.get("participants", [])
    except (OSError, ValueError):
        people = []
    people = [p for p in people if p.get("city", "제주") == city]
    out = []
    for a in ACTIVITIES:
        keys = set(a["keys"])
        n = sum(1 for p in people if keys & set(p.get("interests", [])))
        out.append({k: a[k] for k in ("id", "icon", "title", "sub", "text", "text_any", "keys")} |
                   {"title_any": a.get("title_any", a["title"]), "demo_count": n, "image": f"img/{a['id']}.jpg"})
    return {"items": out, "city": city, "served": bool(city)}


# ── 둘러보기: 해 볼 만한 활동 카드 (직접 정리한 목록. 검색 결과는 저장하지 않으므로 여기에는 쓰지 않는다) ──
# 고르면 그 문장으로 혼디가 그때 검색·매칭을 시작한다. {r}은 고른 지역.
IDEAS = [
    {"icon": "smart_toy", "title": "AI 에이전트 스터디", "img": "img/ideas/ai-agent.jpg", "sub": "만들고 싶은 에이전트를 하나씩 같이 만들어요", "when": "평일 저녁",
     "keys": ["AI 에이전트", "LLM", "AI"], "text": "{r}에서 평일 저녁에 AI 에이전트 같이 공부할 사람을 찾고 있어요."},
    {"icon": "code", "title": "바이브 코딩으로 앱 만들기", "img": "img/ideas/vibe-coding.jpg", "sub": "코딩 몰라도 AI랑 작은 앱 하나 완성", "when": "평일 저녁",
     "keys": ["바이브 코딩", "앱 만들기", "웹 개발"], "text": "{r}에서 평일 저녁에 바이브 코딩으로 앱 같이 만들어 볼 사람 있을까요?"},
    {"icon": "query_stats", "title": "데이터 분석 스터디", "img": "img/ideas/data.jpg", "sub": "공공데이터로 주제 하나씩 분석해요", "when": "평일 저녁",
     "keys": ["데이터 분석", "파이썬"], "text": "{r}에서 평일 저녁에 데이터 분석 스터디 같이 할 사람을 찾아요."},
    {"icon": "sports_tennis", "title": "배드민턴", "img": "img/ideas/badminton.jpg", "sub": "입문도 환영, 둘이면 바로 칠 수 있어요", "when": "평일 저녁",
     "keys": ["배드민턴"], "text": "{r}에서 평일 저녁에 배드민턴 같이 칠 사람을 찾고 있어요. 입문이에요."},
    {"icon": "sports_soccer", "title": "풋살", "img": "img/ideas/futsal.jpg", "sub": "퇴근 후 가볍게 한 게임", "when": "평일 저녁",
     "keys": ["풋살"], "text": "{r}에서 평일 저녁에 풋살 같이 할 사람을 찾고 있어요."},
    {"icon": "directions_run", "title": "러닝 크루", "img": "img/ideas/running.jpg", "sub": "5km부터 천천히 같이 달려요", "when": "평일 저녁",
     "keys": ["러닝"], "text": "{r}에서 평일 저녁에 같이 달릴 러닝 크루를 찾고 있어요."},
    {"icon": "hiking", "title": "주말 아침 산책·등산", "img": "img/ideas/hiking.jpg", "sub": "가까운 산이나 둘레길을 함께 걸어요", "when": "주말 오전",
     "keys": ["산책", "둘레길", "등산", "걷기", "오름 트레킹", "올레길"], "text": "{r}에서 주말 오전에 산책이나 등산 같이 할 사람을 찾고 있어요."},
    {"icon": "movie", "title": "영화 보고 이야기하기", "img": "img/ideas/movie.jpg", "sub": "같이 보고, 근처 카페에서 수다", "when": "주말",
     "keys": ["영화 토론", "영화", "독립영화"], "text": "{r}에서 주말에 영화 보고 이야기 나눌 사람을 찾아요."},
    {"icon": "menu_book", "title": "독서 모임", "img": "img/ideas/book.jpg", "sub": "한 달에 한 권, 부담 없이", "when": "주말",
     "keys": ["독서 모임"], "text": "{r}에서 주말에 독서 모임 같이 할 사람을 찾고 있어요."},
    {"icon": "casino", "title": "보드게임 모임", "img": "img/ideas/boardgame.jpg", "sub": "처음 만나도 금방 친해지는 게임", "when": "주말 오후",
     "keys": ["보드게임"], "text": "{r}에서 주말 오후에 보드게임 같이 할 사람을 찾고 있어요."},
    {"icon": "photo_camera", "title": "사진 산책", "img": "img/ideas/photo-walk.jpg", "sub": "폰 카메라로 동네 골목 찍기", "when": "주말 오후",
     "keys": ["사진", "산책"], "text": "{r}에서 주말 오후에 사진 찍으면서 산책할 사람을 찾아요."},
    {"icon": "translate", "title": "언어 교환", "img": "img/ideas/language.jpg", "sub": "영어·일본어로 편하게 대화해요", "when": "평일 저녁",
     "keys": ["언어 교환", "영어"], "text": "{r}에서 평일 저녁에 영어로 대화 연습할 언어 교환 모임을 찾고 있어요."},
    {"icon": "landscape", "title": "클라이밍", "img": "img/ideas/climbing.jpg", "sub": "실내 암장에서 같이 입문해요", "when": "평일 저녁",
     "keys": ["클라이밍"], "text": "{r}에서 평일 저녁에 클라이밍 같이 시작할 사람을 찾고 있어요."},
    {"icon": "music_note", "title": "우쿨렐레·기타", "img": "img/ideas/ukulele.jpg", "sub": "코드 세 개로 한 곡 완성", "when": "주말 오후",
     "keys": ["우쿨렐레", "기타"], "text": "{r}에서 주말 오후에 우쿨렐레나 기타 같이 배울 사람을 찾아요."},
    {"icon": "eco", "title": "플로깅", "img": "img/ideas/plogging.jpg", "sub": "걸으면서 쓰레기 줍기, 동네가 깨끗해져요", "when": "주말 오전",
     "keys": ["플로깅", "걷기"], "text": "{r}에서 주말 오전에 플로깅 같이 할 사람을 찾고 있어요."},
    {"icon": "palette", "title": "드로잉 모임", "img": "img/ideas/drawing.jpg", "sub": "카페에서 각자 그리고 서로 보여 주기", "when": "주말 오후",
     "keys": ["그림", "드로잉"], "text": "{r}에서 주말 오후에 카페에서 그림 같이 그릴 사람을 찾고 있어요."},
]


# ── 내 참여 대기: 로그인이 없으므로 브라우저가 기억한 대기 번호로만 조회·취소한다 (다른 사람 것은 번호를 모르면 볼 수 없음) ──
@app.get("/api/waitlist")
async def waitlist(ids: str = ""):
    want = [i for i in ids.split(",") if i][:20]
    d = list_waits()
    items = [{k: v for k, v in d[i].items() if k != "owner"} for i in want if i in d]   # 기기·대화 번호는 내보내지 않음
    return {"items": items, "missing": [i for i in want if i not in d]}


def _my_wait(wait_id: str, request: Request) -> bool:
    """대기 번호를 아는 것만으로는 부족: 같은 기기에서 만든 대기만 취소·수락·거절할 수 있다"""
    w = list_waits().get(wait_id[:32]) or {}
    return bool(w) and bool(w.get("owner")) and w["owner"] == _owner(request)


@app.delete("/api/waitlist/{wait_id}")
async def waitlist_cancel(wait_id: str, request: Request):
    if wait_id[:32] not in list_waits():
        return {"ok": False}
    if not _my_wait(wait_id, request):
        raise HTTPException(403, "이 기기에서 등록한 대기만 취소할 수 있어요.")
    return {"ok": cancel_wait(wait_id[:32])}


@app.post("/api/waitlist/{wait_id}/accept")
async def waitlist_accept(wait_id: str, request: Request):
    """모임 초대 수락: 잡아 두었던 자리가 확정된다"""
    if not _my_wait(wait_id, request):
        raise HTTPException(403, "이 기기에서 등록한 대기만 수락할 수 있어요.")
    return open_meetings.accept(wait_id[:32])


@app.post("/api/waitlist/{wait_id}/decline")
async def waitlist_decline(wait_id: str, request: Request):
    """모임 초대 거절: 자리를 다음 대기자에게 넘기고, 나는 다시 대기"""
    if not _my_wait(wait_id, request):
        raise HTTPException(403, "이 기기에서 등록한 대기만 거절할 수 있어요.")
    return open_meetings.decline(wait_id[:32])


@app.get("/api/meetings")
async def meetings_lookup(request: Request, ids: str = ""):
    """참여 신청했거나 내가 연 모임이 아직 있는지 (번호를 아는 경우만)"""
    want = [i for i in ids.split(",") if i][:20]
    open_meetings.sweep()   # 모임장 화면이 다시 읽을 때도 기한 지난 초대를 정리
    me = _owner(request)
    return {"items": [_meeting_for(open_meetings.OPEN_MEETINGS[i], me) for i in want if i in open_meetings.OPEN_MEETINGS],
            "missing": [i for i in want if i not in open_meetings.OPEN_MEETINGS]}


@app.get("/api/meetings/{meeting_id}")
async def meeting_info(meeting_id: str, request: Request):
    """참여 링크(?join=번호)로 들어왔을 때 보여 줄 모임 정보 (mine: 내가 연 모임인지)"""
    m = open_meetings.OPEN_MEETINGS.get(meeting_id[:32])
    if not m:
        raise HTTPException(404, "모임을 찾을 수 없어요. 마감됐거나 시연 서버가 다시 시작됐을 수 있어요.")
    return _meeting_for(m, _owner(request))


def _meeting_for(m: dict, me: str) -> dict:
    """모임 정보 + 보는 사람 기준 정보: 모임장이면 수락을 기다리는 신청 목록, 신청자면 내 신청 상태"""
    mine = bool(me) and m.get("host_owner") == me
    out = {**open_meetings.public(m), "mine": mine}
    if mine:
        out["apps"] = open_meetings.host_apps(m)
    else:
        out["my_app"] = open_meetings.app_status(m, me)
    out["members"] = open_meetings.members_for(m, me)   # 모임 안에 있을 때만: 신고·내보내기 대상 (기기 번호 없이)
    return out


class SafetyIn(BaseModel):
    key: str = Field(max_length=16)
    reason: str = Field(default="", max_length=16)


SAFETY_LIMIT = _limit("HONDI_REPORT_RATE", "10/600")


@app.post("/api/meetings/{meeting_id}/report")
async def meeting_report(meeting_id: str, body: SafetyIn, request: Request):
    """모임 안의 사람을 신고 (같은 모임에 함께 있는 기기에서만). 서로 다른 두 사람에게 신고되면 신청·매칭에서 빠진다."""
    wait = _allow("report:" + _client_ip(request), SAFETY_LIMIT)
    if wait:
        return _too_many(wait)
    r = open_meetings.report(meeting_id[:32], _owner(request), body.key, body.reason or "etc")
    if r.get("reason") == "forbidden":
        raise HTTPException(403, "같은 모임에 함께하는 분만 신고할 수 있어요.")
    return r


@app.post("/api/meetings/{meeting_id}/kick")
async def meeting_kick(meeting_id: str, body: SafetyIn, request: Request):
    """모임장이 함께하는 사람을 내보냄 (모임을 연 기기에서만). reason이 있으면 신고도 함께 남긴다."""
    wait = _allow("report:" + _client_ip(request), SAFETY_LIMIT)
    if wait:
        return _too_many(wait)
    r = open_meetings.kick(meeting_id[:32], _owner(request), body.key, body.reason)
    if r.get("reason") == "forbidden":
        raise HTTPException(403, "모임을 연 기기에서만 내보낼 수 있어요.")
    return r


class DecideIn(BaseModel):
    accept: bool


@app.post("/api/meetings/{meeting_id}/applications/{app_id}")
async def meeting_decide(meeting_id: str, app_id: str, body: DecideIn, request: Request):
    """모임장이 참여 신청을 수락·거절 (모임을 연 기기에서만)"""
    r = open_meetings.decide(meeting_id[:32], app_id[:16], _owner(request), body.accept)
    if r.get("reason") == "forbidden":
        raise HTTPException(403, "모임을 연 기기에서만 수락·거절할 수 있어요.")
    return r


JOIN_LIMIT = _limit("HONDI_JOIN_LIMIT", "10/600")


@app.post("/api/meetings/{meeting_id}/join")
async def meeting_join(meeting_id: str, request: Request):
    """참여 링크로 신청: 모임을 연 사람이 수락해야 확정 (24시간 안에 답이 없으면 신청이 풀림)"""
    wait = _allow("join:" + _client_ip(request), JOIN_LIMIT)
    if wait:
        return _too_many(wait)
    r = open_meetings.join(meeting_id[:32], "", _owner(request))
    if r.get("meeting"):
        r["meeting"] = open_meetings.public(open_meetings.OPEN_MEETINGS.get(meeting_id[:32], r["meeting"]))
    return r


@app.delete("/api/meetings/{meeting_id}/join")
async def meetings_leave(meeting_id: str, request: Request):
    return {"ok": open_meetings.leave(meeting_id[:32], _owner(request))}


@app.post("/api/meetings/{meeting_id}/close")
async def meetings_close(meeting_id: str, request: Request):
    """모집 마감 (모임을 연 기기에서만)"""
    if not open_meetings.close(meeting_id[:32], _owner(request)):
        raise HTTPException(403, "모임을 연 기기에서만 마감할 수 있어요.")
    return {"ok": True, "meeting": open_meetings.public(open_meetings.OPEN_MEETINGS[meeting_id[:32]])}


@app.get("/api/ideas")
async def ideas(region: str = ""):
    """둘러보기 카드: 고른 지역의 관심 인원(가상 참가자)을 세고, 무작위로 섞는다.
    관심 인원이 있는 활동이 앞쪽에 더 자주 오게 해서, 골랐을 때 모임까지 이어질 가능성을 높인다."""
    import random  # noqa: PLC0415
    region = region[:20]
    try:
        city = _city_of(region)
    except Exception:  # noqa: BLE001
        city = "제주" if not region or "제주" in region else ""
    try:
        data = json.loads(PARTICIPANTS_FILE.read_text(encoding="utf-8"))
        people = [p for p in (data if isinstance(data, list) else []) if p.get("city", "제주") == city]
    except (OSError, ValueError):
        people = []
    place = region or "제주시"
    out = []
    for i, it in enumerate(IDEAS):
        keys = set(it["keys"])
        n = sum(1 for p in people if keys & set(p.get("interests", [])))
        out.append({"id": i, "icon": it["icon"], "img": it.get("img", ""), "title": it["title"], "sub": it["sub"], "when": it["when"],
                    "count": n, "text": it["text"].replace("{r}", place), "keys": it["keys"]})
    random.shuffle(out)
    out.sort(key=lambda x: random.random() + (0.6 if x["count"] == 0 else 0))   # 인원 있는 활동이 대체로 앞쪽
    return {"items": out, "served": bool(city)}


# ── 1) 결과 평가 (👍/👎 + 한마디). 이름·연락처는 받지 않고, 개수는 메모리와 로그에만 남긴다 ──
FEEDBACK = {"up": 0, "down": 0, "comments": 0}
FEEDBACK_LIMIT = _limit("HONDI_FEEDBACK_LIMIT", "30/600")


class FeedbackIn(BaseModel):
    session_id: str = Field(max_length=64)
    rating: str = Field(pattern="^(up|down)$")
    comment: str = Field(default="", max_length=200)
    stage: str = Field(default="discover", pattern="^(discover|done)$")


@app.post("/api/feedback")
async def feedback(body: FeedbackIn, request: Request):
    if _allow("fb:" + _client_ip(request), FEEDBACK_LIMIT):
        return JSONResponse({"error": "rate"}, status_code=429)
    comment = " ".join(body.comment.split())[:200]
    if comment:
        FEEDBACK["comments"] += 1
    else:
        FEEDBACK[body.rating] += 1   # 한마디만 따로 보낼 때는 평가 수를 두 번 세지 않는다
    log.info(f"[feedback] {body.session_id[:8]} {body.stage} {body.rating}" + (f" | {comment}" if comment else ""))
    return {"ok": True}


@app.get("/api/status")
async def status():
    """머리말 '캘린더 연결됨' 배지용. 토큰 파일에 갱신 토큰이 있는지만 본다 (네트워크 호출 없음, 토큰 내용은 보내지 않음)."""
    try:
        data = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
        ok = bool(data.get("refresh_token") or data.get("token"))
    except (OSError, ValueError, AttributeError):
        ok = False
    return {"calendar": ok}


@app.post("/api/session")
async def new_session(request: Request):
    wait = _allow("session:" + _client_ip(request), SESSION_LIMIT)
    if wait:
        return _too_many(wait)
    await _sweep_sessions()
    owner = _owner(request)
    s = await runner.session_service.create_session(app_name=APP_NAME, user_id=USER_ID, session_id=uuid.uuid4().hex,
                                                    state={"client_id": owner} if owner else None)
    _last_used[s.id] = time.monotonic()
    return {"session_id": s.id}


@app.post("/api/message")
async def message(body: MessageIn, request: Request):
    s = await _session(body.session_id)
    if not s:
        raise HTTPException(404, "대화를 찾을 수 없어요. 새로 시작해 주세요.")
    _last_used[body.session_id] = time.monotonic()
    edited = _clean_profile(body.profile, s.state.get("profile") or {}) if body.profile else None
    if body.profile and not edited:
        raise HTTPException(400, "관심사를 하나 이상 남겨 주세요.")
    if edited:   # 고친 조건을 대화 상태에 넣는다. 라우터가 보고 검색·매칭부터 다시 한다 (모델이 조건을 다시 뽑지 않음)
        await runner.session_service.append_event(s, Event(author="user", invocation_id="edit-" + uuid.uuid4().hex[:8],
                                                           actions=EventActions(state_delta={"profile_override": edited})))
    elif s.state.get("profile_override"):   # 지난 '고쳐서 다시 찾기'가 중간에 실패해 남아 있으면 비운다 (이번 문장이 우선)
        await runner.session_service.append_event(s, Event(author="user", invocation_id="edit-" + uuid.uuid4().hex[:8],
                                                           actions=EventActions(state_delta={"profile_override": None})))
    calendar_step = False if edited else _calendar_step(s.state.get("phase"), body.text)
    ip = _client_ip(request)
    # 내 PC에서 시험·영상 촬영할 때는 세지 않는다. Cloud Run(K_SERVICE 있음)에서는 주소 머리글을 꾸밀 수 있어 예외를 두지 않는다
    local = not os.getenv("K_SERVICE") and ip in ("127.0.0.1", "::1", "localhost")
    if calendar_step:
        # 캘린더 등록을 '시작'하는 메시지(진행·다시)만 센다. 시간 고르기·Google 확인 답은 같은 흐름이라 세지 않는다
        if s.state.get("phase") in ("awaiting_approval", "create_failed") and not local:
            wait = _allow("cal:" + ip, CAL_IP_LIMIT) or _allow("cal:all", CAL_GLOBAL_LIMIT)
            if wait:
                log.warning(f"[limit] {ip} 캘린더 등록 제한 ({int(wait)}초 뒤 가능)")
                minutes = max(1, round(wait / 60))
                return JSONResponse({"error": "rate", "message": f"캘린더 등록은 잠시 쉬었다가 할 수 있어요. 약 {minutes}분 뒤에 다시 시도해 주세요."},
                                    status_code=429, headers={"Retry-After": str(int(wait))})
    # 검색이 도는 메시지만 센다 (캘린더 단계는 위에서 따로 셈)
    if not calendar_step and not local:
        wait = _allow("ip:" + ip, IP_LIMIT) or _allow("all", GLOBAL_LIMIT)
        if wait:
            log.warning(f"[limit] {ip} 호출 제한 ({int(wait)}초 뒤 가능)")
            return _too_many(wait)

    async def stream():
        yield json.dumps({"type": "start"}, ensure_ascii=False) + "\n"
        texts: dict[str, str] = {}
        sid = body.session_id[:8]
        t0 = time.perf_counter()
        first_seen: dict[str, float] = {}
        try:
            if queue["running"] >= MAX_RUNNING:  # 자리가 없으면 앞에 몇 명 있는지 먼저 알린다
                ahead = queue["waiting"] + 1
                yield json.dumps({"type": "queue", "ahead": ahead}, ensure_ascii=False) + "\n"
            queue["waiting"] += 1
            try:
                await busy.acquire()
            finally:
                queue["waiting"] -= 1
            queue["running"] += 1
            try:
                waited = time.perf_counter() - t0
                if waited > 1:
                    log.info(f"[timing] {sid} 대기열에서 {waited:.1f}s 기다림")
                msg = types.Content(role="user", parts=[types.Part(text=body.text)])
                async for ev in runner.run_async(user_id=USER_ID, session_id=body.session_id, new_message=msg):
                    author = getattr(ev, "author", "") or ""
                    now = time.perf_counter() - t0
                    if author and author not in first_seen:
                        first_seen[author] = now
                        log.info(f"[timing] {sid} {now:6.1f}s 시작: {author}")
                    if author and author != "user":
                        yield json.dumps({"type": "step", "author": author}, ensure_ascii=False) + "\n"
                    # 단계가 끝날 때마다 중간 결과를 보내 화면이 카드를 바로 그리게 한다
                    if author in PARTIAL_AFTER and not getattr(ev, "partial", False):
                        s_mid = await _session(body.session_id)
                        if s_mid:
                            yield json.dumps({"type": "partial", "author": author, "view": _view(s_mid.state)}, ensure_ascii=False) + "\n"
                    parts = (ev.content.parts if ev.content and ev.content.parts else [])
                    text = "".join(p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False))
                    if text and not getattr(ev, "partial", False):
                        texts[author] = text
            finally:
                queue["running"] -= 1
                busy.release()
        except Exception as e:  # noqa: BLE001
            log.exception(f"[error] {sid} 실행 중 오류")   # 원인을 찾을 수 있게 전체 오류를 로그에 남긴다
            name = type(e).__name__
            network = name in ("ConnectError", "ConnectTimeout", "ReadTimeout", "ReadError", "RemoteProtocolError",
                               "TimeoutError", "ServerDisconnectedError") or "timed out" in str(e)
            msg = ("Google 서비스에 잠시 연결하지 못했어요. 잠시 뒤 다시 보내 주세요." if network
                   else f"처리 중 문제가 생겼어요. 다시 보내 주세요. ({name})")
            yield json.dumps({"type": "error", "message": msg, "retry": True}, ensure_ascii=False) + "\n"
        total = time.perf_counter() - t0
        log.info(f"[timing] {sid} {total:6.1f}s 끝 (메시지: {body.text[:12]!r}) 단계별 시작 시각: "
                 + ", ".join(f"{a}={t:.1f}s" for a, t in first_seen.items()))
        s2 = await _session(body.session_id)
        yield json.dumps({"type": "done", "view": _view(s2.state if s2 else {}), "texts": texts}, ensure_ascii=False) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


class NoCacheStatic(StaticFiles):
    """화면 파일(html·css·js)은 매번 새로 확인하게 한다. 배포·수정 뒤 예전 화면이 캐시에서 뜨는 것을 막는다."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app.mount("/", NoCacheStatic(directory=WEB_DIR, html=True), name="web")
