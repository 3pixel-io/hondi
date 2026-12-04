# Calendar MCP 쓰기 진단 (Google 공식 '사용자 확인' 흐름)
# 사용: python test_calendar_raw.py
# Google 확인 요청이 오면 미리보기와 선택지를 그대로 보여 주고, 터미널에서 직접 고른다.
# 만든 테스트 일정(한 달 뒤)은 바로 지운다. 토큰은 출력하지 않는다.
import asyncio
import datetime
import json

from hondi.calendar_write import call_tool, match_choice
from workspace_auth import auth_header_provider

day = datetime.date.today() + datetime.timedelta(days=30)


async def call_with_user(name: str, args: dict) -> dict:
    r = await call_tool(auth_header_provider(), name, args)
    while r["status"] == "input_required":
        print(f"\n[Google 확인 요청] {r['question']}\n{r['message']}")
        for i, ch in enumerate(r["choices"], start=1):
            print(f"  {i}. {ch['label']} ({ch['value']})")
        choice = None
        while choice is None:
            choice = match_choice(input("번호를 고르세요: "), r["choices"])
        r = await call_tool(auth_header_provider(), name, args, r["request_state"], choice)
    return r


async def main():
    print(f"진단 날짜: {day} 19:30-21:00")
    r = await call_with_user("create_event", {"summary": "[혼디 진단] 지워질 일정",
                                              "startTime": f"{day}T19:30:00", "endTime": f"{day}T21:00:00",
                                              "notificationLevel": "NONE"})
    print("\n만들기 결과:", r["status"], json.dumps(r.get("result") or r.get("error"), ensure_ascii=False)[:400])
    eid = (r.get("result") or {}).get("id") if isinstance(r.get("result"), dict) else None
    if eid:
        d = await call_with_user("delete_event", {"eventId": eid, "notificationLevel": "NONE"})
        print("지우기 결과:", d["status"])

asyncio.run(main())
