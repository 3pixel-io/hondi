# 열린 모임과 참여 대기 (모임을 연 사람이 일정 관리, 진행은 회차마다 돌아가며).
#  - 같은 조건으로 나중에 오는 사람은 새로 열지 않고 참여 신청한다.
#  - 조건 비교(관심사·도시·요일·시간대)와 인원 계산은 모델이 아니라 이 코드가 한다.
#  - '누구'는 브라우저마다 만든 기기 번호(owner)로 구분한다. 로그인이 없는 MVP라서 (같은 기기면 같은 사람).
#  - 데모 저장소: 열린 모임은 서버 메모리, 대기 목록은 임시 폴더 파일(참가자 MCP와 함께 읽음).
#    실제 서비스는 계정에 묶어 DB에 두고, 모임을 연 사람이 신청을 수락하면 캘린더 초대를 보낸다.
import datetime
import hashlib
import json
import os
import random
import re
import tempfile
import uuid
from pathlib import Path

OPEN_MEETINGS: dict[str, dict] = {}
STATE_DIR = Path(os.getenv("HONDI_STATE_DIR") or Path(tempfile.gettempdir()) / "hondi")
WAIT_FILE = STATE_DIR / "waitlist.json"
REPORT_FILE = STATE_DIR / "reports.json"
REPORT_LIMIT = int(os.getenv("HONDI_REPORT_LIMIT") or 2)    # 서로 다른 사람에게 이만큼 신고되면 신청·매칭에서 뺀다
SESSIONS = 4   # 매주 4회
INVITE_HOURS = int(os.getenv("HONDI_INVITE_HOURS") or 24)   # 초대에 답할 기한 (지나면 다음 대기자에게)
WAIT_DAYS = int(os.getenv("HONDI_WAIT_DAYS") or 7)           # 대기 기한: 그동안 다시 찾지 않으면 정리 (떠난 사람이 매칭에 잡히지 않게)
KST = datetime.timezone(datetime.timedelta(hours=9))        # 서버(Cloud Run)는 UTC라서 날짜는 한국 시간으로 계산


def _now() -> datetime.datetime:
    return datetime.datetime.now(KST).replace(tzinfo=None)


# ── 대기 목록 파일 ─────────────────────────────────────────
def _load() -> dict:
    try:
        return json.loads(WAIT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = WAIT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, WAIT_FILE)   # 쓰는 중에 다른 프로세스가 반쪽 파일을 읽지 않게


def list_waits() -> dict:
    sweep()
    return _load()


def _owner_of(w: dict) -> str:
    return w.get("owner") or ""


def _next_no() -> int:
    """대기자 표시 번호 ('먼저 기다린 이용자 n'): 지워져도 다시 쓰지 않게 계속 늘린다 (이름이 겹치지 않게)"""
    f = STATE_DIR / "seq"
    try:
        n = int(f.read_text()) + 1
    except (OSError, ValueError):
        n = len(_load()) + 1
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    f.write_text(str(n))
    return n


def add_wait(profile: dict, reason: str = "short", owner: str = "") -> dict:
    """reason: short = 사람이 모자라 대기 / chose = 사람은 모였지만 열지 않고 대기.
    owner = 기기 번호. 같은 사람이 같은 조건으로 또 대기하면 새로 만들지 않는다 (한 사람이 여러 명처럼 보이지 않게)."""
    d = _load()
    key = (sorted(profile.get("interests") or []), profile.get("region") or "제주시", sorted(profile.get("availability") or []))
    for w in d.values():
        if owner and _owner_of(w) == owner and w.get("status") == "waiting" and \
                (sorted(w.get("interests") or []), w.get("region"), sorted(w.get("availability") or [])) == key:
            if reason == "chose":
                w["reason"] = "chose"
            w["touched"] = _now().strftime("%Y-%m-%d %H:%M")   # 같은 조건으로 다시 찾으면 대기 기한을 새로 센다
            _save(d)
            return w
    entry = {"id": uuid.uuid4().hex[:12], "interests": list(profile.get("interests") or [])[:5],
             "region": profile.get("region") or "제주시", "availability": list(profile.get("availability") or [])[:3],
             "created": _now().strftime("%Y-%m-%d %H:%M"), "reason": reason, "owner": owner,
             # Gemini Enterprise에서 올린 대기: 그쪽엔 '내 모임' 화면이 없어 초대에 답할 수 없으므로 기록만 하고 매칭·초대에서 뺀다
             "channel": "ge" if os.getenv("HONDI_GE_AUTH_ID", "").strip() else "web",
             "status": "waiting", "no": _next_no()}
    if owner and blocked(owner):   # 신고가 쌓인 사람: 대기는 기록만 하고 매칭·초대에는 넣지 않는다
        entry.update(status="closed", note="blocked", closed_at=entry["created"])
    d[entry["id"]] = entry
    _save(d)
    return entry


def cancel_wait(wait_id: str) -> bool:
    d = _load()
    w = d.pop(wait_id, None)
    if w is None:
        return False
    _save(d)
    if w.get("status") in ("invited", "joined"):   # 초대·확정 상태에서 지우면 자리를 돌려준다
        _release(w)
    return True


def _set_status(wait_ids: list, status: str, meeting: dict = None) -> None:
    d = _load()
    for w in wait_ids:
        if w in d:
            d[w]["status"] = status
            if status == "invited":
                d[w]["invited_at"] = _now().strftime("%Y-%m-%d %H:%M")
                d[w].pop("expires", None)   # 기한은 '남은 자리 초대'에만 (invite_waiters가 넣음). 처음 함께 매칭된 사람은 기한 없음
                d[w].pop("note", None)
            if meeting is not None:
                d[w]["meeting"] = {k: meeting.get(k) for k in ("id", "title", "weekday", "time", "end", "place")}
    _save(d)


# ── 조건 비교 ─────────────────────────────────────────────
DAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]
CITY_WORDS = {"제주": ("제주", "애월", "조천", "한림", "구좌", "서귀포", "성산", "대정"), "서울": ("서울",),
              "부산": ("부산", "해운대", "서면"), "인천": ("인천", "송도", "부평", "연수", "구월", "청라", "영종", "강화")}


def city_of(region: str) -> str:
    r = region or "제주시"
    for city, words in CITY_WORDS.items():
        if any(w in r for w in words):
            return city
    return r.strip()


def _norm(s: str) -> str:
    return str(s or "").replace(" ", "").lower()


def _interest_match(a: list, b: list) -> bool:
    return any(x and y and (x in y or y in x) for x in map(_norm, a or []) for y in map(_norm, b or []))


def _time_match(availability: list, weekday: str, hhmm: str) -> bool:
    """'평일 저녁', '주말 오전' 같은 말과 모임 요일·시작 시각이 맞는가. 말이 없으면 맞는 것으로 본다."""
    text = " ".join(availability or [])
    if not text.strip():
        return True
    day_ok = True
    if "평일" in text or "주말" in text or any(f"{d}요일" in text for d in DAYS_KO):
        day_ok = (("평일" in text and weekday in DAYS_KO[:5]) or ("주말" in text and weekday in DAYS_KO[5:])
                  or f"{weekday}요일" in text)
    try:
        h = int(hhmm[:2])
    except (TypeError, ValueError):
        return day_ok
    if "아침" in text or "오전" in text:
        t_ok = h < 12
    elif "오후" in text or "낮" in text:
        t_ok = 12 <= h < 18
    elif "저녁" in text or "밤" in text:
        t_ok = h >= 17
    else:
        t_ok = True
    return day_ok and t_ok


# ── 열린 모임 ─────────────────────────────────────────────
def _today() -> str:
    return _now().date().isoformat()


def is_open(m: dict) -> bool:
    """모집 마감을 눌렀거나 마지막 회차 날짜가 지나면 닫힌 모임"""
    return bool(m) and not m.get("closed") and (not m.get("last_date") or _today() <= m["last_date"])


def _pending_apps(m: dict) -> list:
    return [a for a in m.get("applications", []) if a.get("status") == "pending"]


def seats_left(m: dict) -> int:
    """남은 자리 = 최대 − 확정 인원 − 답을 기다리는 초대 − 모임장 수락을 기다리는 참여 신청 (둘 다 자리를 잡아 둠)"""
    return max(0, m["max_size"] - m["count"] - len(m.get("pending", [])) - len(_pending_apps(m)))


def register(state: dict, event: dict, host_owner: str = "") -> dict:
    """모임을 연 사람이 캘린더 등록에 성공하면 열린 모임으로 기록한다."""
    prof = state.get("profile") or {}
    sch = state.get("schedule") or {}
    group = state.get("group") or {}
    start = str(sch.get("start") or "")
    try:
        last = (datetime.date.fromisoformat(start[:10]) + datetime.timedelta(days=7 * (SESSIONS - 1))).isoformat()
    except ValueError:
        last = ""
    m = {"id": uuid.uuid4().hex[:12], "title": event.get("summary", ""), "interests": list(prof.get("interests") or [])[:5],
         "region": prof.get("region") or "제주시", "city": city_of(prof.get("region") or ""),
         "weekday": sch.get("weekday", ""), "time": start[11:16], "end": str(sch.get("end") or "")[11:16],
         "start_date": start[:10], "last_date": last,
         "place": event.get("location", ""), "max_size": state.get("target_size") or group.get("max_size") or 6,
         "count": group.get("count_including_user") or 1, "created": _now().strftime("%Y-%m-%d %H:%M"),
         "host_owner": host_owner, "closed": False, "rotation": list(state.get("rotation") or []),
         "min_size": int(group.get("min_size") or 3),
         "people": ["나"] + [x.get("display_name", "?") for x in group.get("members", [])],
         "names": {x["wait_id"]: x.get("display_name", "?") for x in group.get("members", []) if x.get("wait_id")},
         "pending": [], "declined": [],
         "members_wait": [x.get("wait_id") for x in group.get("members", []) if x.get("wait_id")]}
    OPEN_MEETINGS[m["id"]] = m
    _drop_my_waits(host_owner, m)   # 모임을 열었으니 같은 조건으로 걸어 둔 내 대기는 지운다 (다른 모임에 대기자로 잡히지 않게)
    # 매칭 뒤 캘린더 등록까지 사이에 대기를 취소했거나 다른 모임에 초대된 사람은 이 모임에 넣지 않는다 (한 사람이 두 모임에 잡히지 않게)
    d = _load()
    gone = [w for w in m["members_wait"] if (d.get(w) or {}).get("status") != "waiting"]
    for w in gone:
        m["members_wait"].remove(w)
        m["count"] = max(1, m["count"] - 1)
        _remove_from_rotation(m, m["names"].pop(w, ""))
    if gone:
        _check_min(m)
    if m["members_wait"]:   # 처음부터 함께 매칭된 대기자: 이미 인원에 들어 있음, 초대 확인만 받는다
        _set_status(m["members_wait"], "invited", m)
    invite_waiters(m)        # 남은 자리가 있으면 조건이 맞는 대기자에게 먼저 초대 (수락해야 확정)
    return m


def _fresh(w: dict) -> bool:
    """대기 기한(7일) 안인지: 정리 전이라도 기한이 지난 대기는 초대하지 않는다"""
    limit = (_now() - datetime.timedelta(days=WAIT_DAYS)).strftime("%Y-%m-%d %H:%M")
    return (w.get("touched") or w.get("created") or "9999") >= limit


def invite_waiters(m: dict) -> list:
    """남은 자리만큼, 조건이 맞는 대기자를 먼저 기다린 순서로 초대한다. 초대는 '보류'로 자리를 잡아 두기만 한다."""
    if not is_open(m):
        return []
    seats = seats_left(m)
    if not seats:
        return []
    d = _load()
    skip = set(m.get("declined", []))
    cands = sorted((w for w in d.values()
                    if w.get("status") == "waiting" and w["id"] not in skip and _fresh(w) and w.get("channel") != "ge"
                    and not (m.get("host_owner") and _owner_of(w) == m["host_owner"])
                    and _owner_of(w) not in m.get("declined_owners", [])
                    and _owner_of(w) not in m.get("kicked_owners", []) and not blocked(_owner_of(w))
                    and city_of(w.get("region", "")) == m["city"] and _interest_match(w.get("interests"), m["interests"])
                    and _time_match(w.get("availability"), m["weekday"], m["time"])),
                   key=lambda w: w.get("created", ""))
    picked = [w["id"] for w in cands[:seats]]
    if picked:
        _set_status(picked, "invited", m)
        d = _load()
        until = (_now() + datetime.timedelta(hours=INVITE_HOURS)).strftime("%Y-%m-%d %H:%M")
        for k in picked:
            d[k]["expires"] = until   # 화면에 '~까지 답해 주세요'
        _save(d)
        m.setdefault("pending", []).extend(picked)
    return picked


def _sessions_done(m: dict) -> int:
    try:
        start = datetime.date.fromisoformat(m.get("start_date", ""))
    except ValueError:
        return 0
    return sum(1 for i in range(SESSIONS) if start + datetime.timedelta(days=7 * i) < _now().date())


def _turns(rot: list, name: str) -> int:
    return sum(1 for x in rot if x == name)


def _add_to_rotation(m: dict, name: str) -> None:
    """나중에 들어온 사람: 남은 회차 중 진행을 가장 많이 맡은 사람(2번 이상)의 한 자리를 넘겨받는다.
    모두 한 번씩이면 순서는 그대로 (사람이 회차보다 많은 경우)."""
    people = m.setdefault("people", list(dict.fromkeys(m.get("rotation") or ["나"])))
    if name not in people:
        people.append(name)
    rot = m.get("rotation") or []
    if not rot or name in rot:
        return
    done = min(_sessions_done(m), len(rot))
    future = [i for i in range(done, len(rot)) if _turns(rot, rot[i]) >= 2]
    if future:
        i = max(future, key=lambda i: (_turns(rot, rot[i]), i))   # 가장 많이 맡은 사람의 마지막 자리
        rot[i] = name


def _remove_from_rotation(m: dict, name: str) -> None:
    """나간 사람: 사람 목록에서 빼고, 그 사람이 맡을 남은 회차는 진행을 가장 적게 맡은 사람에게 (같으면 랜덤)."""
    people = [p for p in m.get("people", []) if p != name]
    m["people"] = people
    rot = m.get("rotation") or []
    if not people:
        return
    done = min(_sessions_done(m), len(rot))
    for i in range(done, len(rot)):
        if rot[i] == name:
            least = min(_turns(rot, p) for p in people)
            rot[i] = random.choice([p for p in people if _turns(rot, p) == least])


def _drop_my_waits(owner: str, m: dict, keep: str = "") -> None:
    """같은 사람(기기)이 같은 조건(관심사·도시·시간대)으로 걸어 둔 대기를 지운다 (참여가 정해졌거나 모임을 열었을 때)."""
    if not owner:
        return
    d = _load()
    gone = [k for k, w in d.items() if k != keep and _owner_of(w) == owner and w.get("status") == "waiting"
            and city_of(w.get("region", "")) == m["city"] and _interest_match(w.get("interests"), m["interests"])
            and _time_match(w.get("availability"), m["weekday"], m["time"])]   # 시간대가 다른 대기는 남김 (주 2회 모임도 가능)
    for k in gone:   # 지우지 않고 '정리됨'으로 둔다: 내 대기 탭이 이유를 보여 줄 수 있게 (매칭·초대에는 안 잡힘)
        d[k]["status"] = "closed"
        d[k]["note"] = "settled"
        d[k]["closed_at"] = _now().strftime("%Y-%m-%d %H:%M")
    if gone:
        _save(d)


def _check_min(m: dict) -> None:
    """최소 인원 밑으로 떨어지면: 모임장 화면에 경고, 마감했던 모집도 다시 열고 대기자에게 초대 (마지막 회차가 지난 모임은 제외)"""
    if m["count"] < m.get("min_size", 3):
        m["below_min"] = True
        if m.get("closed") and (not m.get("last_date") or _today() <= m["last_date"]):
            m["closed"] = False
            m["reopened"] = True
    else:
        m["below_min"] = False


def sweep() -> None:
    """정리: 기한이 지난 초대는 자리를 다음 대기자에게 넘기고, 서버가 다시 켜져 모임이 사라진 초대·확정은 다시 대기로.
    마지막 회차에서 1주가 지난 모임은 메모리에서 지운다 (그 모임의 확정 대기는 목록에서도 정리)."""
    app_limit = (_now() - datetime.timedelta(hours=INVITE_HOURS)).strftime("%Y-%m-%d %H:%M")
    for m in OPEN_MEETINGS.values():   # 모임장이 24시간 안에 답하지 않은 참여 신청은 풀어 준다
        late = [a for a in _pending_apps(m) if a.get("at", "9999") < app_limit]
        for a in late:
            a["status"] = "expired"
        if late:
            invite_waiters(m)
    old_day = (_now().date() - datetime.timedelta(days=7)).isoformat()
    done_ids = [k for k, m in OPEN_MEETINGS.items() if m.get("last_date") and m["last_date"] < old_day]
    for k in done_ids:
        OPEN_MEETINGS.pop(k, None)
    d = _load()
    if done_ids:
        finished = [k for k, w in d.items() if (w.get("meeting") or {}).get("id") in done_ids]
        for k in finished:   # 모임이 끝까지 진행됨: 대기 목록에서 지움 (다시 대기로 돌리지 않음)
            d.pop(k)
        if finished:
            _save(d)
    limit = (_now() - datetime.timedelta(hours=INVITE_HOURS)).strftime("%Y-%m-%d %H:%M")
    expired, orphan = [], []
    for k, w in d.items():
        if w.get("status") not in ("invited", "joined"):
            continue
        m = OPEN_MEETINGS.get((w.get("meeting") or {}).get("id", ""))
        if not m:
            orphan.append(k)
        elif w["status"] == "invited" and k in m.get("pending", []) and (w.get("invited_at") or "9999") < limit:
            expired.append(k)
    # 대기 기한: 7일 동안 다시 찾지 않은 대기는 '정리됨', 정리된 지 7일 지난 기록은 지운다
    now_s = _now().strftime("%Y-%m-%d %H:%M")
    wait_limit = (_now() - datetime.timedelta(days=WAIT_DAYS)).strftime("%Y-%m-%d %H:%M")
    changed = False
    for k in list(d):
        w = d[k]
        if w.get("status") == "waiting" and (w.get("touched") or w.get("created") or now_s) < wait_limit:
            w.update(status="closed", note="wait_expired", closed_at=now_s)
            changed = True
        elif w.get("status") == "closed" and (w.get("closed_at") or now_s) < wait_limit:
            d.pop(k)
            changed = True
    if changed:
        _save(d)
    if orphan:
        for k in orphan:
            d[k]["status"] = "waiting"
            d[k].pop("meeting", None)
            d[k]["note"] = "meeting_lost"
        _save(d)
    for k in expired:
        decline(k, expired=True)


def accept(wait_id: str, name: str = "") -> dict:
    """초대 수락: 보류였던 자리를 확정한다 (처음부터 함께 매칭된 대기자는 인원 변화 없이 확정만)."""
    d = _load()
    w = d.get(wait_id)
    if not w or w.get("status") != "invited":
        return {"ok": False, "reason": "no_invite"}
    m = OPEN_MEETINGS.get((w.get("meeting") or {}).get("id", ""))
    if not m or (wait_id in m.get("pending", []) and not is_open(m)):
        d[wait_id]["status"] = "waiting"     # 모임이 사라졌거나 닫힘: 다시 대기 (다른 모임에 초대될 수 있게)
        d[wait_id].pop("meeting", None)
        _save(d)
        if m and wait_id in m.get("pending", []):
            m["pending"].remove(wait_id)
        return {"ok": False, "reason": "gone"}
    if wait_id in m.get("pending", []):
        m["pending"].remove(wait_id)
        m["count"] += 1
        nm = name or f"먼저 기다린 이용자 {w.get('no', '')}".strip()
        m.setdefault("names", {})[wait_id] = nm
        _add_to_rotation(m, nm)
        _check_min(m)
    _set_status([wait_id], "joined", m)
    _drop_my_waits(_owner_of(w), m, keep=wait_id)
    return {"ok": True, "meeting": public(m)}


def decline(wait_id: str, expired: bool = False) -> dict:
    """초대 거절: 자리를 돌려주고 다음 대기자에게 넘긴다. 거절한 사람은 다시 대기 상태로 (그 모임에는 다시 초대하지 않음)."""
    w = _load().get(wait_id)
    if not w or w.get("status") not in ("invited", "joined"):
        return {"ok": False, "reason": "no_invite"}
    d = _load()
    d[wait_id]["status"] = "waiting"
    d[wait_id].pop("meeting", None)
    if expired:
        d[wait_id]["note"] = "invite_expired"
    _save(d)
    _release(w)
    return {"ok": True}


def _release(w: dict) -> None:
    m = OPEN_MEETINGS.get((w.get("meeting") or {}).get("id", ""))
    if not m:
        return
    wid = w["id"]
    if wid in m.get("pending", []):
        m["pending"].remove(wid)
    else:   # 확정됐던 자리 (처음부터 함께 매칭됐거나 수락했던 사람)
        m["count"] = max(1, m["count"] - 1)
        name = m.get("names", {}).pop(wid, "")
        if name:
            _remove_from_rotation(m, name)
        _check_min(m)
    m.setdefault("declined", []).append(wid)
    invite_waiters(m)   # 빈 자리를 다음 대기자에게


def public(m: dict) -> dict:
    """화면·참여 링크로 내보내는 모임 정보 (연 사람의 기기 번호·대기 번호 목록은 빼고)"""
    out = {k: v for k, v in m.items() if k not in ("host_owner", "pending", "members_wait", "declined", "joined_owners", "names", "people", "join_names", "declined_owners", "applications", "kicked_owners")}
    out["pending_apps"] = len(_pending_apps(m))
    # 진행 순서의 '나'는 모임을 연 사람 기준이라, 남에게 보여 줄 때는 '모임장'으로 바꾼다 (참여자가 자기 차례로 오해하지 않게)
    out["rotation"] = ["모임장" if n == "나" else n for n in m.get("rotation") or []]
    out["pending_n"] = len(m.get("pending", []))
    out["seats_left"] = seats_left(m)
    out["open"] = is_open(m)
    return out


def clamp_target(text: str, group: dict) -> int:
    """'진행 5명' 같은 말에서 원하는 인원을 읽는다. 최소 인원~활동별 최대 안으로 맞춘다. 없으면 지금 인원."""
    lo = int(group.get("min_size") or 3)
    hi = int(group.get("max_size") or 6)
    now = int(group.get("count_including_user") or lo)
    m = re.search(r"(\d{1,2})\s*명", text or "")
    want = int(m.group(1)) if m else now
    return max(lo, max(now, min(hi, want))) if m else max(lo, min(hi, now))


def decline_open(meeting_id: str, owner: str) -> None:
    """'신청 안 할래요': 이 사람에게는 나중에 자리가 나도 그 모임 초대를 보내지 않는다"""
    m = OPEN_MEETINGS.get(meeting_id)
    if m and owner and owner not in m.setdefault("declined_owners", []):
        m["declined_owners"].append(owner)


def owner_of_state(state: dict, fallback: str = "") -> str:
    """지금 사람의 기기 번호 (웹은 브라우저가 보낸 번호, 없으면 대화 번호)"""
    return str((state or {}).get("client_id") or fallback or "")


def find_open(profile: dict, exclude_owner: str = "", skip_ids=()) -> dict:
    """같은 관심사·도시·시간대의 열린 모임 (자리 남은 것 먼저).
    exclude_owner: 내가 연 모임은 빼기 / skip_ids: 이미 '신청 안 할래요'로 거절한 모임은 빼기"""
    sweep()
    if exclude_owner and blocked(exclude_owner):   # 신고가 쌓인 사람에게는 열린 모임을 보여 주지 않는다
        return {}
    prof = profile or {}
    city = city_of(prof.get("region") or "")
    hits = [m for m in OPEN_MEETINGS.values()
            if is_open(m) and not (exclude_owner and m.get("host_owner") == exclude_owner) and m["id"] not in set(skip_ids or ())
            and not (exclude_owner and exclude_owner in m.get("kicked_owners", []))
            and m["city"] == city and _interest_match(prof.get("interests"), m["interests"])
            and _time_match(prof.get("availability"), m["weekday"], m["time"])]
    if not hits:
        return {}
    hits.sort(key=lambda m: (seats_left(m) <= 0, m["created"]))
    return public(hits[0])


def join(meeting_id: str, name: str = "", owner: str = "") -> dict:
    """참여 신청: 모임장이 수락해야 확정된다. 신청은 자리를 잡아 두고(보류), 24시간 안에 답이 없으면 풀린다.
    owner: 신청한 기기. 내가 연 모임에는 신청할 수 없고, 같은 기기가 두 번 신청해도 한 번으로 센다."""
    m = OPEN_MEETINGS.get(meeting_id)
    if not m or not is_open(m):
        return {"ok": False, "reason": "gone"}
    if owner and owner == m.get("host_owner"):
        return {"ok": False, "reason": "own", "meeting": public(m)}
    if owner and owner in m.get("kicked_owners", []):   # 모임장이 내보낸 사람은 같은 모임에 다시 신청할 수 없다
        return {"ok": False, "reason": "removed"}
    if owner and blocked(owner):                         # 신고가 쌓인 사람은 신청할 수 없다
        return {"ok": False, "reason": "blocked"}
    apps = m.setdefault("applications", [])
    if owner:
        mine = [a for a in apps if a.get("owner") == owner and a.get("status") in ("pending", "accepted")]
        if mine:
            return {"ok": True, "already": True, "status": mine[-1]["status"], "meeting": public(m)}
    if seats_left(m) <= 0:
        return {"ok": False, "reason": "full", "meeting": public(m)}
    m["joined_n"] = m.get("joined_n", 0) + 1
    app = {"id": uuid.uuid4().hex[:10], "owner": owner, "name": name or f"참여 신청자 {m['joined_n']}",
           "status": "pending", "at": _now().strftime("%Y-%m-%d %H:%M")}
    apps.append(app)
    if _ge():   # Gemini Enterprise에는 모임장이 신청을 수락할 화면이 없다 → 신청 즉시 확정 (웹은 모임장 수락)
        _accept(m, app)
        return {"ok": True, "pending": False, "status": "accepted", "app_id": app["id"], "meeting": public(m)}
    return {"ok": True, "pending": True, "status": "pending", "app_id": app["id"], "meeting": public(m)}


def _ge() -> bool:
    return bool(os.getenv("HONDI_GE_AUTH_ID", "").strip())


def _accept(m: dict, app: dict) -> None:
    """참여 신청 확정: 인원 +1, 진행 순서에 넣고, 이 사람의 같은 조건 대기는 정리"""
    app["status"] = "accepted"
    m["count"] += 1
    if app.get("owner"):
        m.setdefault("joined_owners", []).append(app["owner"])
        m.setdefault("join_names", {})[app["owner"]] = app["name"]
        _drop_my_waits(app["owner"], m)
    _add_to_rotation(m, app["name"])
    _check_min(m)


def decide(meeting_id: str, app_id: str, owner: str, accept: bool) -> dict:
    """모임장이 참여 신청을 수락·거절한다 (모임을 연 기기에서만). 수락하면 인원·진행 순서에 들어가고, 거절하면 자리를 대기자에게."""
    m = OPEN_MEETINGS.get(meeting_id)
    if not m:
        return {"ok": False, "reason": "gone"}
    if not owner or owner != m.get("host_owner"):
        return {"ok": False, "reason": "forbidden"}
    app = next((a for a in m.get("applications", []) if a.get("id") == app_id and a.get("status") == "pending"), None)
    if not app:
        return {"ok": False, "reason": "no_app"}
    if accept:
        _accept(m, app)
    else:
        app["status"] = "rejected"
        invite_waiters(m)   # 비게 된 자리를 대기자에게
    return {"ok": True, "meeting": public(m)}


def app_status(m: dict, owner: str) -> str:
    """이 기기의 마지막 참여 신청 상태 (pending/accepted/rejected/expired/cancelled, 없으면 빈 값)"""
    mine = [a for a in (m or {}).get("applications", []) if owner and a.get("owner") == owner]
    return mine[-1]["status"] if mine else ""


def host_apps(m: dict) -> list:
    """모임장 화면용: 수락을 기다리는 신청 (기기 번호는 빼고)"""
    return [{"id": a["id"], "name": a["name"], "at": a["at"]} for a in _pending_apps(m)]


def leave(meeting_id: str, owner: str = "") -> bool:
    m = OPEN_MEETINGS.get(meeting_id)
    if not m:
        return False
    pend = [a for a in _pending_apps(m) if owner and a.get("owner") == owner]
    if pend:   # 수락 전 신청 취소: 잡아 둔 자리를 풀고 대기자에게
        for a in pend:
            a["status"] = "cancelled"
        invite_waiters(m)
        return True
    joined = m.setdefault("joined_owners", [])
    if not owner or owner not in joined:   # 신청한 그 기기만 취소할 수 있게 (아무나 인원을 줄이지 못하게)
        return False
    if owner in joined:
        joined.remove(owner)
        for a in m.get("applications", []):
            if a.get("owner") == owner and a.get("status") == "accepted":
                a["status"] = "cancelled"
        name = m.get("join_names", {}).pop(owner, "")
        if name:
            _remove_from_rotation(m, name)
    m["count"] = max(1, m["count"] - 1)
    _check_min(m)
    invite_waiters(m)
    return True


def close(meeting_id: str, owner: str) -> bool:
    """모집 마감 (모임을 연 기기에서만)"""
    m = OPEN_MEETINGS.get(meeting_id)
    if not m or not owner or m.get("host_owner") != owner:
        return False
    m["closed"] = True
    if m.get("pending"):   # 답을 기다리던 초대는 바로 취소, 그 사람들은 다시 대기 (다른 모임에 초대될 수 있게)
        d = _load()
        for wid in m["pending"]:
            if wid in d:
                d[wid]["status"] = "waiting"
                d[wid].pop("meeting", None)
                d[wid]["note"] = "invite_cancelled"
        _save(d)
        m["pending"] = []
    return True


# ── 안전: 모임에 들어온 뒤 (신고·내보내기) ───────────────────────
#  - 모임장은 함께하는 사람을 내보낼 수 있다. 내보낸 사람은 같은 모임에 다시 신청·초대되지 않는다.
#  - 모임 안의 사람(모임장·확정된 참여자)은 서로를 신고할 수 있다. 같은 사람이 여러 번 신고해도 한 번으로 센다.
#  - 서로 다른 사람에게 REPORT_LIMIT(2)번 신고되면: 참여 신청·열린 모임 안내·대기 초대·매칭에서 빠진다.
#  - 판단은 모델이 아니라 이 코드가 한다. 화면에는 기기 번호 대신 모임마다 다른 '사람 번호(key)'만 보낸다.
REPORT_REASONS = {"sales": "영업·홍보·투자 권유", "recruit": "종교·단체 가입 권유", "contact": "불편한 연락·만남 요구",
                  "offtopic": "모임 목적과 다른 행동", "etc": "기타"}


def _load_reports() -> dict:
    try:
        return json.loads(REPORT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_reports(r: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = REPORT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, REPORT_FILE)


def report_count(owner: str) -> int:
    """서로 다른 신고자 수"""
    return len(_load_reports().get(owner or "", {})) if owner else 0


def blocked(owner: str) -> bool:
    return bool(owner) and report_count(owner) >= REPORT_LIMIT


def _key(m: dict, kind: str, ref: str) -> str:
    return hashlib.sha256(f"{m['id']}:{kind}:{ref}".encode()).hexdigest()[:10]


def people_of(m: dict) -> list:
    """모임 안의 실제 사람: 모임장 + 수락된 참여 신청자 + 초대를 수락한 대기자 (가상 참가자는 신고 대상이 아님)"""
    out = []
    if m.get("host_owner"):
        out.append({"key": _key(m, "host", m["host_owner"]), "name": "모임장", "owner": m["host_owner"], "kind": "host", "ref": ""})
    for o in m.get("joined_owners", []):
        out.append({"key": _key(m, "app", o), "name": m.get("join_names", {}).get(o, "참여자"), "owner": o, "kind": "app", "ref": o})
    d = _load()
    for wid, nm in (m.get("names") or {}).items():
        w = d.get(wid) or {}
        if w.get("status") == "joined" and _owner_of(w) and wid not in m.get("pending", []):
            out.append({"key": _key(m, "wait", wid), "name": nm, "owner": _owner_of(w), "kind": "wait", "ref": wid})
    return out


def members_for(m: dict, viewer: str) -> list:
    """화면용: 보는 사람이 모임 안에 있을 때만, 자기 자신을 뺀 사람 목록 (기기 번호는 빼고)"""
    ps = people_of(m)
    if not viewer or viewer not in {p["owner"] for p in ps}:
        return []
    return [{"key": p["key"], "name": p["name"], "host": p["kind"] == "host"} for p in ps if p["owner"] != viewer]


def report(meeting_id: str, owner: str, key: str, reason: str = "etc") -> dict:
    """모임 안의 사람이 다른 사람을 신고한다. 같은 모임에 함께 있는 사람만 신고할 수 있다."""
    m = OPEN_MEETINGS.get(meeting_id)
    if not m:
        return {"ok": False, "reason": "gone"}
    ps = people_of(m)
    if not owner or owner not in {p["owner"] for p in ps}:
        return {"ok": False, "reason": "forbidden"}
    target = next((p for p in ps if p["key"] == key), None)
    if not target or target["owner"] == owner:
        return {"ok": False, "reason": "no_member"}
    r = _load_reports()
    r.setdefault(target["owner"], {})[owner] = {"reason": reason if reason in REPORT_REASONS else "etc",
                                                "meeting": m["id"], "at": _now().strftime("%Y-%m-%d %H:%M")}
    _save_reports(r)
    if blocked(target["owner"]):
        _block(target["owner"])
    return {"ok": True}


def _block(owner: str) -> None:
    """신고가 쌓인 사람: 걸어 둔 대기는 정리, 수락 전 신청은 취소, 이 사람이 연 모임은 더 이상 안내하지 않는다"""
    d = _load()
    changed = False
    for w in d.values():
        if _owner_of(w) == owner and w.get("status") == "waiting":
            w.update(status="closed", note="blocked", closed_at=_now().strftime("%Y-%m-%d %H:%M"))
            changed = True
    if changed:
        _save(d)
    for m in OPEN_MEETINGS.values():
        for a in _pending_apps(m):
            if a.get("owner") == owner:
                a["status"] = "cancelled"
        if m.get("host_owner") == owner:
            m["closed"] = True
            m["host_blocked"] = True


def kick(meeting_id: str, owner: str, key: str, reason: str = "") -> dict:
    """모임장이 함께하는 사람을 내보낸다 (모임을 연 기기에서만). reason을 주면 신고도 함께 남긴다."""
    m = OPEN_MEETINGS.get(meeting_id)
    if not m:
        return {"ok": False, "reason": "gone"}
    if not owner or owner != m.get("host_owner"):
        return {"ok": False, "reason": "forbidden"}
    target = next((p for p in people_of(m) if p["key"] == key and p["kind"] != "host"), None)
    if not target:
        return {"ok": False, "reason": "no_member"}
    if reason:
        report(meeting_id, owner, key, reason)
    for lst in ("kicked_owners", "declined_owners"):   # 먼저 기록: 아래에서 자리를 넘길 때 이 사람에게 다시 가지 않게
        if target["owner"] not in m.setdefault(lst, []):
            m[lst].append(target["owner"])
    if target["kind"] == "app":
        o = target["owner"]
        if o in m.get("joined_owners", []):
            m["joined_owners"].remove(o)
        for a in m.get("applications", []):
            if a.get("owner") == o and a.get("status") == "accepted":
                a["status"] = "removed"
        name = m.get("join_names", {}).pop(o, "")
        if name:
            _remove_from_rotation(m, name)
        m["count"] = max(1, m["count"] - 1)
        _check_min(m)
    else:
        d = _load()
        w = dict(d.get(target["ref"]) or {})
        if w:
            d[target["ref"]].update(status="waiting", note="removed")
            d[target["ref"]].pop("meeting", None)
            _save(d)
            _release(w)   # 인원·진행 순서에서 빼고, 이 대기는 이 모임에 다시 초대하지 않음
    invite_waiters(m)   # 빈 자리를 다음 대기자에게
    return {"ok": True, "meeting": public(m)}
