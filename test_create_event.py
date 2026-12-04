# create_event 진단: 입력값을 하나씩 늘려 가며 어디서 실패하는지 본다. 만든 일정은 바로 지운다.
# 사용: python test_create_event.py
# 출력에는 성공/실패와 오류 문장만 나온다 (토큰은 출력하지 않음).
import asyncio
import datetime
import json

from mcp import ClientSession, types
from mcp.client.streamable_http import streamablehttp_client

from workspace_auth import auth_header_provider

URL = "https://calendarmcp.googleapis.com/mcp/v1"
day = datetime.date.today() + datetime.timedelta(days=30)  # 한 달 뒤 (실제 데모 시간과 겹치지 않게)
START, END = f"{day}T19:30:00", f"{day}T21:00:00"

BASE = {"summary": "[혼디 진단] 지워질 일정", "startTime": START, "endTime": END}
CASES = [
    ("1. 기본 일정", {}),
    ("2. + 반복(매주 4회)", {"recurrenceData": ["RRULE:FREQ=WEEKLY;COUNT=4"]}),
    ("3. + 반복 + 시간대", {"recurrenceData": ["RRULE:FREQ=WEEKLY;COUNT=4"], "timeZone": "Asia/Seoul"}),
    ("4. + Meet 링크", {"addGoogleMeetUrl": True}),
    ("5. + 데모 초대(메일 없음)", {"attendees": [{"email": "demo-01@example.com", "displayName": "데모 참가자 1"}],
                              "notificationLevel": "NONE"}),
    ("6. 혼디가 쓰는 전체 조합", {"recurrenceData": ["RRULE:FREQ=WEEKLY;COUNT=4"], "timeZone": "Asia/Seoul",
                             "addGoogleMeetUrl": True, "notificationLevel": "NONE", "location": "제주시 공공장소",
                             "attendees": [{"email": "demo-01@example.com", "displayName": "데모 참가자 1"}]}),
]


async def ask_user(context, params):
    """Google이 보낸 '사용자 확인 요청'을 터미널에 보여 주고 직접 y/n을 받는다."""
    print("\n   [Google 확인 요청]", getattr(params, "message", ""))
    schema = getattr(params, "requestedSchema", None) or {}
    print("   요청 양식:", json.dumps(schema, ensure_ascii=False)[:500])
    answer = input("   이 일정을 만들까요? (y/n): ").strip().lower()
    if answer != "y":
        return types.ElicitResult(action="decline")
    content = {}
    for key, prop in (schema.get("properties") or {}).items():
        if prop.get("type") == "boolean":
            content[key] = True
        elif prop.get("enum"):
            content[key] = prop["enum"][0]
        elif "default" in prop:
            content[key] = prop["default"]
    print("   보낸 답:", content)
    return types.ElicitResult(action="accept", content=content)


def _text(result) -> str:
    parts = [c.text for c in (result.content or []) if getattr(c, "type", "") == "text"]
    if getattr(result, "structuredContent", None):
        parts.append(json.dumps(result.structuredContent, ensure_ascii=False))
    return " ".join(parts)


def _event_id(result) -> str:
    sc = getattr(result, "structuredContent", None) or {}
    if isinstance(sc, dict) and sc.get("id"):
        return sc["id"]
    try:
        return json.loads(_text(result)).get("id", "")
    except (ValueError, AttributeError):
        return ""


def _explain(e: BaseException) -> str:
    """연결 예외 안에 숨은 HTTP 오류 본문(서버가 보낸 거절 이유)까지 꺼낸다."""
    out = []
    stack = [e]
    while stack:
        x = stack.pop()
        stack.extend(getattr(x, "exceptions", []) or [])
        resp = getattr(x, "response", None)
        if resp is not None:
            try:
                resp.read()
                body = resp.text
            except Exception:  # noqa: BLE001
                body = "(본문 읽기 실패)"
            out.append(f"HTTP {resp.status_code} 본문: {body[:400]}")
        elif not getattr(x, "exceptions", None):
            out.append(repr(x)[:200])
    return " | ".join(out)


async def read_check():
    try:
        async with streamablehttp_client(URL, headers=auth_header_provider()) as (read, write, _):
            async with ClientSession(read, write) as s:
                await s.initialize()
                print("0-a. 연결(initialize): 성공")
                r = await s.call_tool("list_calendars", {"pageSize": 3})
                print(f"0-b. 읽기(list_calendars): {'실패 → ' + _text(r)[:200] if r.isError else '성공'}")
    except Exception as e:  # noqa: BLE001
        print(f"0. 읽기 확인: 예외 → {_explain(e)}")


async def run_case(name: str, extra: dict):
    args = {**BASE, **extra}
    try:
        async with streamablehttp_client(URL, headers=auth_header_provider()) as (read, write, _):
            async with ClientSession(read, write, elicitation_callback=ask_user) as s:
                await s.initialize()
                r = await s.call_tool("create_event", args)
                if r.isError:
                    print(f"{name}: 실패 → {_text(r)[:300]}")
                    return
                eid = _event_id(r)
                print(f"{name}: 성공 (meet 링크 {'있음' if 'meet.google.com' in _text(r) else '없음'})")
                if eid:
                    await s.call_tool("delete_event", {"eventId": eid, "notificationLevel": "NONE"})
                else:
                    print("   ↳ 일정 id를 못 찾았어요. 캘린더에서 '[혼디 진단]' 일정을 직접 지워 주세요.")
    except Exception as e:  # 연결이 끊기는 경우 진짜 원인을 펼쳐서 보여 준다
        print(f"{name}: 예외 → {_explain(e)}")


async def main():
    print(f"진단 날짜: {day} 19:30-21:00 (만든 일정은 바로 지움)")
    await read_check()
    for name, extra in CASES[:1] + CASES[-1:]:
        await run_case(name, extra)

asyncio.run(main())
