# 일정 조율·캘린더 쓰기 규칙 (모델이 아니라 코드가 지키는 것들)
# - 참가자 시간과 내 빈 시간을 맞추는 계산은 코드로 한다 (최대 5회 시도).
# - 승인·확정 시간 없이 캘린더에 쓰지 않는다 (create_meeting_event).
# - 데모에서는 초대 메일을 보내지 않고(@example.com, notificationLevel=NONE), 누구나 드나드는 공개된 장소만 쓴다 (집·차·술집 제외).
import datetime
import os
import json
import re
from typing import Any, Optional

MAX_TRIES = 5
DURATION_MIN = 90
DAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]


# ── 매칭 결과(find_group)를 상태에 저장 ─────────────────────
def _unwrap(resp: Any) -> Any:
    if isinstance(resp, dict):
        if "structuredContent" in resp and resp["structuredContent"]:
            resp = resp["structuredContent"]
        elif "content" in resp and isinstance(resp["content"], list):
            for c in resp["content"]:
                if isinstance(c, dict) and c.get("type") == "text":
                    try:
                        return _unwrap(json.loads(c["text"]))
                    except (ValueError, KeyError):
                        pass
        if isinstance(resp, dict) and set(resp) == {"result"}:
            resp = resp["result"]
    return resp


def save_group(tool, args, tool_context, tool_response) -> Optional[dict]:
    """matching 에이전트의 after_tool_callback: find_group 결과를 state['group']에 둔다."""
    name = getattr(tool, "name", "")
    if name == "find_group":
        group = _unwrap(tool_response)
        if isinstance(group, dict) and "members" in group:
            tool_context.state["group"] = group
            tool_context.state["rotation"] = []   # 사람이 바뀌면 진행 순서도 새로 뽑는다
    elif name == "register_interest":   # 화면에 '관심 등록 완료'는 실제로 등록했을 때만 보이게
        res = _unwrap(tool_response)
        ok = bool(isinstance(res, dict) and res.get("registered"))
        tool_context.state["interest_registered"] = ok
        if ok:   # '내 대기' 탭에서 확인·취소할 수 있게 같은 참여 대기 목록에도 넣는다
            from .meetings import add_wait  # noqa: PLC0415
            tool_context.state["waitlist_entry"] = add_wait(tool_context.state.get("profile") or {}, "short", _session_id(tool_context))
            tool_context.state["role"] = "member"
    return None


def fill_region(tool, args, tool_context) -> Optional[dict]:
    """matching 에이전트의 before_tool_callback: find_group의 지역은 모델이 아니라 프로필 값으로 코드가 넣는다."""
    if getattr(tool, "name", "") == "find_group":
        region = ((tool_context.state.get("profile") or {}).get("region") or "").strip()
        args["region"] = region or "제주시"
        args["exclude"] = _session_id(tool_context)   # 자기 자신의 대기와는 매칭하지 않게
    return None


def _session_id(ctx) -> str:
    """지금 사람을 가리키는 번호: 브라우저 기기 번호(state client_id)가 있으면 그것, 없으면 대화 번호"""
    cid = (getattr(ctx, "state", None) or {}).get("client_id")
    if cid:
        return str(cid)
    inv = getattr(ctx, "_invocation_context", None)
    sess = getattr(inv, "session", None) or getattr(ctx, "session", None)
    return str(getattr(sess, "id", "") or "")


def rotation_for(members: list[dict], sessions: int = 4) -> list[str]:
    """회차별 진행자: 모두 한 번씩 돌아가도록 섞은 순서를 반복한다 (혼디가 랜덤 배정, 모델이 정하지 않음)."""
    import random  # noqa: PLC0415
    names = ["나"] + [m.get("display_name", "?") for m in members or []]
    random.shuffle(names)
    return [names[i % len(names)] for i in range(sessions)]


_PM = None


def _participants():
    """참가자 MCP 서버의 함수를 같은 프로세스에서 직접 쓰기 (모델이 도구를 못 부른 경우의 대비책)"""
    global _PM
    if _PM is None:
        import importlib.util  # noqa: PLC0415
        from pathlib import Path  # noqa: PLC0415
        path = Path(__file__).resolve().parent.parent / "participant_mcp" / "server.py"
        spec = importlib.util.spec_from_file_location("hondi_participants_direct", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _PM = mod
    return _PM


def _ensure_group(callback_context):
    """매칭 에이전트가 find_group을 실제로 부르지 않고 글로만 쓰고 끝낸 경우(모델 실수),
    코드가 프로필 값으로 직접 사람을 모은다. 조건 완화 순서·기준 인원은 같은 함수라 결과가 같다."""
    st = callback_context.state
    if st.get("off_topic") or st.get("asking") or (st.get("group") or {}).get("members") is not None:
        return None
    prof = st.get("profile") or {}
    if not prof.get("interests"):
        return None
    import logging  # noqa: PLC0415
    logging.getLogger("hondi").warning("[matching] 모델이 find_group을 부르지 않아 코드가 직접 부름")
    try:
        pm = _participants()
    except Exception:  # noqa: BLE001 - 참가자 서버를 못 불러오면 모델이 쓴 글 그대로 둔다 (대화 전체를 오류로 만들지 않게)
        logging.getLogger("hondi").exception("[matching] 참가자 서버를 불러오지 못함")
        return None
    group = pm.find_group(list(prof.get("interests") or [])[:5], [], list(prof.get("availability") or [])[:3],
                                       (prof.get("region") or "").strip() or "제주시", _session_id(callback_context))
    st["group"] = group
    st["rotation"] = []
    if group.get("enough"):
        text = f"함께할 사람을 모았어요. 나를 포함해 {group.get('count_including_user')}명이에요."
    else:   # 모자라면 참여 대기에 올린다 (모델이 register_interest를 부르던 자리)
        from .meetings import add_wait  # noqa: PLC0415
        st["waitlist_entry"] = add_wait(prof, "short", _session_id(callback_context))
        st["interest_registered"] = True
        st["role"] = "member"
        text = "아직 함께할 사람이 모자라요. 참여 대기에 올려 두고, 비슷한 분이 생기면 알려 드릴게요."
    from google.genai import types  # noqa: PLC0415
    return types.Content(role="model", parts=[types.Part(text=text)])


def finish_matching(callback_context):
    """matching 에이전트의 after_agent_callback: (필요하면 코드가 대신 매칭) → 승인 대기 상태 정하기"""
    content = _ensure_group(callback_context)
    mark_awaiting_approval(callback_context)
    return content


def mark_awaiting_approval(callback_context) -> None:
    """matching 에이전트의 after_agent_callback: 인원이 모이면 승인 대기 상태로."""
    group = callback_context.state.get("group") or {}
    callback_context.state["phase"] = "awaiting_approval" if group.get("enough") else "discover"
    callback_context.state["approved"] = False
    return None


# ── 일정 맞추기 (코드) ─────────────────────────────────────
def _parse_slot(s: str):
    # "수 19:00-22:00"
    day, rng = s.split(" ", 1)
    start, end = rng.split("-")
    return day, start, end


def _fits_everyone(members: list[dict], start: datetime.datetime, minutes: int) -> list[str]:
    """맞지 않는 참가자 이름 목록을 돌려준다 (빈 목록이면 모두 가능)."""
    day = DAYS_KO[start.weekday()]
    s, e = start.strftime("%H:%M"), (start + datetime.timedelta(minutes=minutes)).strftime("%H:%M")
    misfit = []
    for m in members:
        ok = False
        for slot in m.get("fitting_slots", []):
            d, ss, ee = _parse_slot(slot)
            if d == day and ss <= s and e <= ee:
                ok = True
        if not ok:
            misfit.append(m.get("display_name", m.get("id", "?")))
    return misfit


def pick_slot(free_windows: list[str], tool_context) -> dict:
    """내 캘린더의 빈 시간 후보 중에서 데모 참가자 모두가 되는 시간을 고른다 (최대 5개 후보만 확인).

    Args:
        free_windows: suggest_time 결과의 빈 시간들. 각 항목은 "시작|끝" 형식의 ISO 시각
            (예: "2026-12-09T18:00:00|2026-12-09T22:00:00"). 시간순으로 넣는다.
    """
    members = (tool_context.state.get("group") or {}).get("members", [])
    attempts = []
    # 참가자 모두가 되는 요일의 후보를 먼저 본다 (같은 요일 안에서는 날짜순). 시도는 최대 5번.
    common = None
    for m in members:
        days = {_parse_slot(x)[0] for x in m.get("fitting_slots", [])}
        common = days if common is None else common & days
    common = common or set()

    def _weekday(w: str) -> str:
        try:
            return DAYS_KO[datetime.datetime.fromisoformat(w.split("|")[0].strip()[:19]).weekday()]
        except ValueError:
            return ""
    ordered = [w for w in free_windows if _weekday(w) in common] + [w for w in free_windows if _weekday(w) not in common]
    near = []  # 모두 맞지는 않지만 가장 가까운 시간들 (5번 실패하면 사용자에게 2개를 보여 준다)
    for i, w in enumerate(ordered[:MAX_TRIES], start=1):
        try:
            ws, we = [datetime.datetime.fromisoformat(x.strip()[:19]) for x in w.split("|")]
        except ValueError:
            attempts.append({"try": i, "window": w, "result": "형식 오류"})
            continue
        t = ws.replace(minute=0 if ws.minute == 0 else 30, second=0)
        if t < ws:
            t += datetime.timedelta(minutes=30)
        best_misfit = None
        while t + datetime.timedelta(minutes=DURATION_MIN) <= we:
            misfit = _fits_everyone(members, t, DURATION_MIN)
            if not misfit:
                end = t + datetime.timedelta(minutes=DURATION_MIN)
                attempts.append({"try": i, "window": w, "result": f"확정 {t:%m-%d} ({DAYS_KO[t.weekday()]}) {t:%H:%M}-{end:%H:%M}"})
                pick = {"ok": True, "start": t.isoformat(timespec="seconds"), "end": end.isoformat(timespec="seconds"),
                        "weekday": DAYS_KO[t.weekday()], "attempts": attempts, "max_tries": MAX_TRIES}
                tool_context.state["schedule"] = pick
                return pick
            if best_misfit is None or len(misfit) < len(best_misfit):
                best_misfit = misfit
                best_t = t
            t += datetime.timedelta(minutes=30)
        if best_misfit:
            near.append((len(best_misfit), best_t, best_misfit))
        attempts.append({"try": i, "window": w, "result": f"안 맞음: {', '.join(best_misfit or ['시간 부족'])}"})
    fail = {"ok": False, "attempts": attempts, "max_tries": MAX_TRIES, "candidates": nearest_candidates(near)}
    tool_context.state["schedule"] = fail
    return fail


def nearest_candidates(near: list, k: int = 2) -> list[dict]:
    """안 되는 사람이 가장 적은 시간부터, 날짜가 겹치지 않게 k개 고른다 (코드가 계산, 사용자가 고름)."""
    out, days = [], set()
    for n, t, misfit in sorted(near, key=lambda x: (x[0], x[1])):
        if t.date() in days:
            continue
        days.add(t.date())
        end = t + datetime.timedelta(minutes=DURATION_MIN)
        out.append({"start": t.isoformat(timespec="seconds"), "end": end.isoformat(timespec="seconds"),
                    "weekday": DAYS_KO[t.weekday()], "misfit": misfit,
                    "label": f"{t:%m-%d} ({DAYS_KO[t.weekday()]}) {t:%H:%M}-{end:%H:%M} · 안 되는 분: {', '.join(misfit)}"})
        if len(out) == k:
            break
    return out


def schedule_from_candidate(schedule: dict, cand: dict) -> dict:
    """사용자가 고른 후보로 일정을 확정한다. 안 되는 분은 온라인·다음 회차 참여로 안내한다."""
    attempts = list(schedule.get("attempts", [])) + [
        {"try": "선택", "window": f"{cand['start']}|{cand['end']}", "result": f"사용자가 고름: {cand['label']}"}]
    return {"ok": True, "start": cand["start"], "end": cand["end"], "weekday": cand["weekday"],
            "attempts": attempts, "max_tries": schedule.get("max_tries", MAX_TRIES),
            "chosen_by_user": True, "misfit": cand.get("misfit", [])}


def skip_without_slot(callback_context):
    """meeting 에이전트의 before_agent_callback: 시간이 확정되지 않았으면 모델을 부르지 않고 건너뛴다.
    확정됐으면 활동 종류·맞는 장소·온라인 가능 여부를 코드가 정해 상태에 둔다 (지시문에서 씀)."""
    from .activity import activity_kind, online_ok, venue_for  # noqa: PLC0415
    st = callback_context.state
    interests = (st.get("profile") or {}).get("interests")
    kind = activity_kind(interests)
    online_people = any(m.get("mode") == "온라인" for m in (st.get("group") or {}).get("members", []))
    st["activity_kind"] = kind
    label = venue_for(kind, interests)[0]
    # 모인 사람들의 가운데 동네와, 찾은 장소 중 거기서 가장 가까운 곳 (코드가 계산)
    from .geo import meet_area, pick_nearest_place  # noqa: PLC0415
    prof = st.get("profile") or {}
    area = meet_area(prof.get("region") or "제주시", (st.get("group") or {}).get("members", []))
    places = [it for it in ((st.get("opportunities") or {}).get("items") or []) if it.get("kind") == "장소"]
    pick = pick_nearest_place(area, places)
    st["meet_area"] = area
    st["venue_pick"] = pick or {}
    st["venue_hint"] = f"{label} (모인 사람들의 가운데: {area['name']} 근처)" if area else label
    st["rotation"] = st.get("rotation") or rotation_for((st.get("group") or {}).get("members", []))
    st["online_note"] = "온라인 참여를 적는다" if (online_ok(kind) and online_people) else "온라인 참여는 적지 않는다"
    if not (st.get("schedule") or {}).get("ok"):
        from google.genai import types  # noqa: PLC0415
        return types.Content(role="model", parts=[types.Part(text="")])
    return None


# ── 캘린더 쓰기 안전장치 ───────────────────────────────────
def _blocked(tool_context, msg: str) -> dict:
    tool_context.state["calendar_event"] = {"ok": False, "error": f"코드가 막음: {msg}"}
    return {"error": msg}


# ── 결과에서 링크 찾기 (확정 카드는 모델이 아니라 코드가 쓴다) ──
def _find_strings(obj: Any, needle: str) -> list[str]:
    found = []
    if isinstance(obj, str):
        if needle in obj:
            import re
            found += re.findall(r"https?://[^\s\"'<>)]*" + re.escape(needle) + r"[^\s\"'<>)]*", obj) or [obj]
    elif isinstance(obj, dict):
        for v in obj.values():
            found += _find_strings(v, needle)
    elif isinstance(obj, list):
        for v in obj:
            found += _find_strings(v, needle)
    return found


# ── 모임 일정 만들기 (Google 공식 '사용자 확인' 흐름) ─────────────
FOLLOW_UP_DAYS = 14  # F-07: 첫 모임 2주 뒤 출석·만족도 확인


def follow_up_date(start_iso: str) -> str:
    """첫 모임 2주 뒤 날짜 (예: '2026-12-23 (수)'). 형식이 이상하면 빈 문자열."""
    try:
        d = datetime.datetime.fromisoformat(str(start_iso)[:19]) + datetime.timedelta(days=FOLLOW_UP_DAYS)
    except ValueError:
        return ""
    return f"{d:%Y-%m-%d} ({DAYS_KO[d.weekday()]})"


def with_account(link: str, owner: str) -> str:
    """일정 링크를 일정을 만든 계정으로 열게 한다. 브라우저 기본 계정이 다르면 '일정을 찾을 수 없음'이 뜨기 때문."""
    if not link or not owner or "authuser=" in link:
        return link
    from urllib.parse import quote  # noqa: PLC0415
    return f"{link}{'&' if '?' in link else '?'}authuser={quote(owner)}"


def calendar_event_from_result(result: Any, args: dict, owner: str = "", n: Optional[int] = None) -> dict:
    meet = _find_strings(result, "meet.google.com")
    link = _find_strings(result, "calendar.google.com") or _find_strings(result, "google.com/calendar")
    return {"ok": True, "error": "", "meet": meet[0] if meet else "", "link": link[0] if link else "",
            "summary": args.get("summary", ""), "location": args.get("location", ""),
            "attendees": n if n is not None else len(args.get("attendees", [])), "no_guests": "attendees" not in args,
            "follow_up": follow_up_date(args.get("startTime", ""))}


def no_guests() -> bool:
    """HONDI_NO_GUESTS=1: 캘린더 일정에 참석자(@example.com)를 넣지 않는다.
    시연 계정이 Google 캘린더 사용 한도(외부 초대 수)에 걸렸을 때 쓴다. 모임 인원은 혼디 안에서 그대로 센다."""
    return os.getenv("HONDI_NO_GUESTS", "").strip().lower() in ("1", "true", "yes")


_URL = re.compile(r"(https?://|www\.)\S+", re.I)
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def safe_text(text: str, limit: int) -> str:
    """캘린더에 쓰는 글: 링크·제어 문자를 빼고 길이를 자른다 (공개 웹 앱에서 누구나 쓸 수 있으므로)."""
    t = _CTRL.sub("", _URL.sub("", str(text or ""))).strip()
    return t[:limit]


def safe_summary(summary: str) -> str:
    """일정 제목은 '[혼디] ○○ 첫 모임' 형식으로만 쓴다."""
    body = safe_text(summary, 80).replace("[혼디]", "").replace("\n", " ").strip(" -·:")
    body = body.replace("첫 모임", "").strip(" -·:")[:30] or "관심사"
    return f"[혼디] {body} 첫 모임"


async def create_meeting_event(summary: str, location: str, description: str, tool_context) -> dict:
    """확정된 시간으로 매주 4회 반복 모임을 캘린더에 만든다. 시간·초대 대상·알림은 코드가 정한다.

    Google이 사용자 확인을 요구하면 미리보기와 선택지를 사용자에게 보여 주고 답을 기다린다 (여기서 대신 승인하지 않음).

    Args:
        summary: 일정 제목 (예: "[혼디] AI 에이전트·바이브 코딩 스터디 첫 모임")
        location: 공개된 장소 이름 (예: "제주청년센터 청년다락", "OO 스터디카페", "OO 체육관")
        description: 첫 모임 진행안 요약
    """
    from .activity import activity_kind, fit_location  # noqa: PLC0415
    st = tool_context.state
    prof = st.get("profile") or {}
    area = (st.get("meet_area") or {}).get("name")
    near = f"{area} 근처" if area else (prof.get("region") or "제주시")
    location = fit_location(activity_kind(prof.get("interests")), location, near, prof.get("interests"))
    if not st.get("approved"):
        return _blocked(tool_context, "사용자 승인 없이 캘린더에 쓸 수 없어요.")
    schedule = st.get("schedule") or {}
    if not schedule.get("ok"):
        return _blocked(tool_context, "확정된 시간이 없어요.")

    from .calendar_write import call_tool  # noqa: PLC0415  (승인·시간 확인을 통과한 뒤에만 네트워크 준비)
    from .calendar_auth import calendar_headers  # noqa: PLC0415
    members = (st.get("group") or {}).get("members", [])
    summary, description = safe_summary(summary), safe_text(description, 600)
    args = {
        "summary": summary,
        "startTime": schedule["start"],
        "endTime": schedule["end"],
        "timeZone": "Asia/Seoul",
        "recurrenceData": ["RRULE:FREQ=WEEKLY;COUNT=4"],
        "addGoogleMeetUrl": True,
        "location": location,
        # F-07: 후속 확인 날짜를 같은 일정 설명에 적는다 (일정을 하나 더 만들면 Google 확인 창이 한 번 더 뜬다)
        "description": f"{description}\n\n[진행 순서 · 혼디가 랜덤 배정] "
                       + " · ".join(f"{i + 1}회 {n}" for i, n in enumerate(st.get("rotation") or []))
                       + f"\n[혼디 후속] {follow_up_date(schedule['start'])}에 출석과 만족도를 여쭤보고 다음 주제를 제안해요.",
        "attendees": [{"email": f"{m['id']}@example.com", "displayName": m["display_name"]} for m in members],
        "notificationLevel": "NONE",  # 데모: 초대 메일을 보내지 않는다
        # 연락처는 넘기지 않는다: 참석자끼리 서로의 이메일을 못 보고, 남을 초대하거나 일정을 바꾸지 못한다 (모임장만 변경)
        "guestPermissions": {"guestsCanSeeGuests": False, "guestsCanInviteOthers": False, "guestsCanModify": False},
    }
    if no_guests():   # 캘린더 사용 한도 대비: 참석자 없이 모임장 일정만 만든다
        args.pop("attendees", None)
        args.pop("guestPermissions", None)
    st["guest_n"] = len(members)
    r = await call_tool(calendar_headers(st), "create_event", args)
    if r["status"] == "input_required":
        st["pending_google"] = {"args": args, **{k: r[k] for k in ("message", "question", "choices", "request_state")}}
        return {"status": "waiting_user_confirmation",
                "note": "Google이 사용자 확인을 요청했어요. 확인 창은 다음 단계에서 코드가 사용자에게 보여 준다. 등록됐다고 말하지 말 것."}
    if r["status"] == "done":
        st["calendar_event"] = calendar_event_from_result(r["result"], args, st.get("calendar_owner", ""), st.get("guest_n"))
        from .meetings import register  # noqa: PLC0415  (열린 모임으로 기록: 나중에 같은 조건으로 오면 참여자로)
        st["open_meeting_id"] = register(st, st["calendar_event"], _session_id(tool_context))["id"]
        return {"status": "created"}
    st["calendar_event"] = {"ok": False, "error": r.get("error", "")}
    return {"status": "error", "error": r.get("error", "")}
