# 일정 조율·캘린더 쓰기 규칙 (모델이 아니라 코드가 지키는 것들)
# - 참가자 시간과 내 빈 시간을 맞추는 계산은 코드로 한다 (최대 5회 시도).
# - 승인 없이 create_event를 부르면 막는다.
# - 데모에서는 초대 메일을 보내지 않고(@example.com, notificationLevel=NONE), 공공장소만 쓴다.
import datetime
import json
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
    if getattr(tool, "name", "") == "find_group":
        group = _unwrap(tool_response)
        if isinstance(group, dict) and "members" in group:
            tool_context.state["group"] = group
    return None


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
    for i, w in enumerate(free_windows[:MAX_TRIES], start=1):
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
            best_misfit = misfit
            t += datetime.timedelta(minutes=30)
        attempts.append({"try": i, "window": w, "result": f"안 맞음: {', '.join(best_misfit or ['시간 부족'])}"})
    fail = {"ok": False, "attempts": attempts, "max_tries": MAX_TRIES}
    tool_context.state["schedule"] = fail
    return fail


# ── 캘린더 쓰기 안전장치 ───────────────────────────────────
def _blocked(tool_context, msg: str) -> dict:
    tool_context.state["calendar_event"] = {"ok": False, "error": f"코드가 막음: {msg}"}
    return {"error": msg}


def guard_calendar_write(tool, args, tool_context) -> Optional[dict]:
    """meeting 에이전트의 before_tool_callback."""
    if getattr(tool, "name", "") != "create_event":
        return None
    if not tool_context.state.get("approved"):
        return _blocked(tool_context, "사용자 승인 없이 캘린더에 쓸 수 없어요.")
    schedule = tool_context.state.get("schedule") or {}
    if not schedule.get("ok"):
        return _blocked(tool_context, "확정된 시간이 없어요. 일정 조율부터 다시 해야 해요.")
    # 시간은 코드가 고른 값으로 고정
    args["startTime"] = schedule["start"]
    args["endTime"] = schedule["end"]
    # 데모: 초대 메일을 보내지 않고, 실제 주소는 넣지 않는다
    args["notificationLevel"] = "NONE"
    args.pop("attendeeEmails", None)
    attendees = [a for a in args.get("attendees", []) if str(a.get("email", "")).endswith("@example.com")]
    if not attendees:
        attendees = [{"email": f"{m['id']}@example.com", "displayName": m["display_name"]}
                     for m in (tool_context.state.get("group") or {}).get("members", [])]
    args["attendees"] = attendees
    return None


def finish(callback_context) -> None:
    """모임 설계가 끝나면 승인 상태를 닫는다 (다음 요청은 처음부터)."""
    callback_context.state["phase"] = "done"
    callback_context.state["approved"] = False
    return None


# ── 캘린더 등록 결과 기록 (확정 카드는 모델이 아니라 코드가 쓴다) ──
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


def record_calendar_result(tool, args, tool_context, tool_response) -> Optional[dict]:
    """meeting 에이전트의 after_tool_callback: create_event 결과를 state['calendar_event']에 남긴다."""
    if getattr(tool, "name", "") != "create_event":
        return None
    resp = _unwrap(tool_response)
    text = json.dumps(resp, ensure_ascii=False, default=str) if not isinstance(resp, str) else resp
    is_error = (isinstance(resp, dict) and (resp.get("error") or resp.get("isError"))) \
        or (isinstance(tool_response, dict) and tool_response.get("isError"))
    meet = _find_strings(resp, "meet.google.com")
    link = _find_strings(resp, "calendar.google.com") or _find_strings(resp, "google.com/calendar")
    tool_context.state["calendar_event"] = {
        "ok": not is_error,
        "error": (text[:300] if is_error else ""),
        "meet": meet[0] if meet else "",
        "link": link[0] if link else "",
        "summary": args.get("summary", ""),
        "location": args.get("location", ""),
        "attendees": len(args.get("attendees", [])),
    }
    return None


# ── 모임 일정 만들기 (Google 공식 '사용자 확인' 흐름) ─────────────
def calendar_event_from_result(result: Any, args: dict) -> dict:
    meet = _find_strings(result, "meet.google.com")
    link = _find_strings(result, "calendar.google.com") or _find_strings(result, "google.com/calendar")
    return {"ok": True, "error": "", "meet": meet[0] if meet else "", "link": link[0] if link else "",
            "summary": args.get("summary", ""), "location": args.get("location", ""),
            "attendees": len(args.get("attendees", []))}


async def create_meeting_event(summary: str, location: str, description: str, tool_context) -> dict:
    """확정된 시간으로 매주 4회 반복 모임을 캘린더에 만든다. 시간·초대 대상·알림은 코드가 정한다.

    Google이 사용자 확인을 요구하면 미리보기와 선택지를 사용자에게 보여 주고 답을 기다린다 (여기서 대신 승인하지 않음).

    Args:
        summary: 일정 제목 (예: "[혼디] AI 에이전트·바이브 코딩 스터디 첫 모임")
        location: 공공장소 이름 (예: "제주청년센터 본점")
        description: 첫 모임 진행안 요약
    """
    from .calendar_write import call_tool  # noqa: PLC0415
    from workspace_auth import auth_header_provider  # noqa: PLC0415

    st = tool_context.state
    if not st.get("approved"):
        return _blocked(tool_context, "사용자 승인 없이 캘린더에 쓸 수 없어요.")
    schedule = st.get("schedule") or {}
    if not schedule.get("ok"):
        return _blocked(tool_context, "확정된 시간이 없어요.")
    members = (st.get("group") or {}).get("members", [])
    args = {
        "summary": summary,
        "startTime": schedule["start"],
        "endTime": schedule["end"],
        "timeZone": "Asia/Seoul",
        "recurrenceData": ["RRULE:FREQ=WEEKLY;COUNT=4"],
        "addGoogleMeetUrl": True,
        "location": location,
        "description": description,
        "attendees": [{"email": f"{m['id']}@example.com", "displayName": m["display_name"]} for m in members],
        "notificationLevel": "NONE",  # 데모: 초대 메일을 보내지 않는다
    }
    r = await call_tool(auth_header_provider(), "create_event", args)
    if r["status"] == "input_required":
        st["pending_google"] = {"args": args, **{k: r[k] for k in ("message", "question", "choices", "request_state")}}
        return {"status": "waiting_user_confirmation",
                "note": "Google이 사용자 확인을 요청했어요. 확인 창은 다음 단계에서 코드가 사용자에게 보여 준다. 등록됐다고 말하지 말 것."}
    if r["status"] == "done":
        st["calendar_event"] = calendar_event_from_result(r["result"], args)
        return {"status": "created"}
    st["calendar_event"] = {"ok": False, "error": r.get("error", "")}
    return {"status": "error", "error": r.get("error", "")}
