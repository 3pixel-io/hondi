# 일정 맞추기를 모델 없이 코드로 한다 (PRD 7.2: 판단 지점의 순서·횟수는 코드로 고정).
#  1) list_calendars → 기본 캘린더 id
#  2) suggest_time → 내 빈 시간들
#  3) pick_slot 계산 (최대 5번) → state['schedule']
# 읽기 도구만 쓰므로 Google 확인 창이 뜨지 않는다. 형식이 예상과 다르면 예전 모델 방식(fallback)으로 넘어간다.
import datetime
import json
import logging
import re
from typing import Any, AsyncGenerator

from google.adk.agents import BaseAgent
from google.adk.events import Event, EventActions
from google.genai import types

from .calendar_write import call_tool
from .clock import today_kst
from .scheduling import MAX_TRIES, pick_slot

log = logging.getLogger("hondi.schedule")
KST = datetime.timezone(datetime.timedelta(hours=9))  # 한국은 서머타임이 없어 고정 오프셋이면 충분
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


def _to_kst(s: str) -> str:
    t = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo:
        t = t.astimezone(KST).replace(tzinfo=None)
    return t.isoformat(timespec="seconds")


def _primary_id(payload: Any) -> str:
    items = []

    def walk(o):
        if isinstance(o, dict):
            if "id" in o:
                items.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(payload)
    for it in items:
        if it.get("primary"):
            return str(it["id"])
    for it in items:
        if "@" in str(it.get("id", "")) and "group.calendar" not in str(it["id"]):
            return str(it["id"])
    return ""


def free_windows(payload: Any) -> list[str]:
    """suggest_time 결과에서 (시작, 끝) 쌍을 찾아 '시작|끝'(한국 시간, 오프셋 없음)으로 바꾼다."""
    found = []

    def val(v):
        if isinstance(v, dict):  # {"dateTime": "..."} 형태
            v = v.get("dateTime") or v.get("date_time") or ""
        return v if isinstance(v, str) and ISO.match(v) else ""

    def walk(o):
        if isinstance(o, dict):
            sk = next((k for k in o if k.lower() in ("start", "starttime", "start_time")), None)
            ek = next((k for k in o if k.lower() in ("end", "endtime", "end_time")), None)
            if sk and ek and val(o[sk]) and val(o[ek]):
                try:
                    found.append(f"{_to_kst(val(o[sk]))}|{_to_kst(val(o[ek]))}")
                except ValueError:
                    pass
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(payload)
    return sorted(dict.fromkeys(found))


class _State:  # pick_slot은 tool_context.state만 쓴다
    def __init__(self, state: dict):
        self.state = state


def schedule_text(sch: dict) -> str:
    lines = ["**일정 맞추기**"]
    for a in sch.get("attempts", []):
        w = str(a.get("window", "")).replace("|", " ~ ").replace("T", " ")
        lines.append(f"- 시도 {a['try']}/{sch.get('max_tries', MAX_TRIES)} · {w} · {a['result']}")
    if sch.get("ok"):
        lines.append(f"확정: {sch['start'][5:10]}({sch['weekday']}) {sch['start'][11:16]}-{sch['end'][11:16]}")
    else:
        lines.append(f"{MAX_TRIES}번 안에 모두 맞는 시간을 찾지 못했어요.")
    return "\n".join(lines)


class CodeSchedule(BaseAgent):
    """일정 맞추기 (코드, 모델 없음). 빈 시간을 못 읽으면 캘린더에 아무것도 만들지 않고 안내만 한다."""
    model_config = {"arbitrary_types_allowed": True}

    def _event(self, ctx, text: str, delta: dict) -> Event:
        return Event(invocation_id=ctx.invocation_id, author=self.name, branch=ctx.branch,
                     content=types.Content(role="model", parts=[types.Part(text=text)]),
                     actions=EventActions(state_delta=delta))

    async def _windows(self, tomorrow: str, two_weeks: str, state=None) -> tuple[list[str], str]:
        from .calendar_auth import calendar_headers  # noqa: PLC0415

        headers = calendar_headers(state)
        cal = await call_tool(headers, "list_calendars", {})
        cal_id = _primary_id(cal.get("result")) if cal["status"] == "done" else ""
        if not cal_id:
            log.warning("[schedule] 기본 캘린더를 찾지 못함: %s", str(cal)[:300])
            return [], ""
        r = await call_tool(headers, "suggest_time", {
            "attendeeEmails": [cal_id], "startTime": f"{tomorrow}T18:00:00", "endTime": f"{two_weeks}T22:30:00",
            "durationMinutes": 90,
            "preferences": {"startHour": "18:00", "endHour": "22:30", "excludeWeekends": True, "pageSize": 20}})
        if r["status"] != "done":
            log.warning("[schedule] suggest_time 실패: %s", str(r)[:300])
            return [], cal_id
        wins = free_windows(r["result"])
        if not wins:
            log.warning("[schedule] 빈 시간 형식을 읽지 못함: %s", json.dumps(r["result"], ensure_ascii=False, default=str)[:500])
        return wins, cal_id

    async def _run_async_impl(self, ctx) -> AsyncGenerator[Event, None]:
        today = today_kst()
        tomorrow = (today + datetime.timedelta(days=1)).isoformat()
        two_weeks = (today + datetime.timedelta(days=15)).isoformat()
        owner = ""
        try:
            wins, owner = await self._windows(tomorrow, two_weeks, ctx.session.state)
        except Exception as e:  # noqa: BLE001 - 어떤 오류든 안내로 끝낸다
            log.warning("[schedule] 빈 시간 읽기 오류: %r", e)
            wins = []
        if not wins:  # 연결 오류·형식 변화·2주 저녁이 꽉 참 → 등록하지 않음 (다음 단계는 시간이 없으면 건너뜀)
            sch = {"ok": False, "attempts": [], "max_tries": MAX_TRIES, "candidates": [], "no_windows": True}
            yield self._event(ctx, "**일정 맞추기**\n앞으로 2주 저녁에 캘린더 빈 시간을 읽지 못했어요. "
                                   "캘린더에는 아무것도 만들지 않았어요.",
                              {"schedule": sch, **({"calendar_owner": owner} if owner else {})})
            return
        box = _State({"group": ctx.session.state.get("group") or {}})
        sch = pick_slot(wins, box)
        text = schedule_text(sch)
        # calendar_owner: 일정 링크를 '이 계정으로 열기'에 쓴다 (다른 계정으로 열면 "일정을 찾을 수 없음")
        yield self._event(ctx, text, {"schedule": sch, "schedule_text": text, "calendar_owner": owner})
