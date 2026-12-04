# 혼디 앞부분(데모 문장 → 매칭) 자동 테스트. 캘린더는 건드리지 않는다 ("진행"을 보내지 않음).
# 사용: python eval_discover.py        (기본 3회)
#       python eval_discover.py 10     (10회)
# 결과: 화면 표 + docs/eval_results.json (검색 결과 원문·토큰은 저장하지 않고 숫자만 저장)
import asyncio
import datetime
import json
import sys
import time
from pathlib import Path

from google.adk.runners import InMemoryRunner
from google.genai import types

from hondi.agent import root_agent

DEMO = "이번 AI 캠프 끝나도 에이전트와 바이브 코딩 공부를 계속하고 싶은데 제주엔 같이 할 사람이 없어요. 제주시, 평일 저녁 돼요."
OUT = Path(__file__).resolve().parent / "docs" / "eval_results.json"


async def one_run(runner: InMemoryRunner, i: int) -> dict:
    session = await runner.session_service.create_session(app_name="hondi", user_id="eval")
    t0 = time.perf_counter()
    error = ""
    try:
        async for _ in runner.run_async(user_id="eval", session_id=session.id,
                                        new_message=types.Content(role="user", parts=[types.Part(text=DEMO)])):
            pass
    except Exception as e:  # noqa: BLE001
        error = repr(e)[:200]
    sec = round(time.perf_counter() - t0, 1)
    s = await runner.session_service.get_session(app_name="hondi", user_id="eval", session_id=session.id)
    st = s.state if s else {}
    profile = st.get("profile") or {}
    opp = st.get("opportunities") or {}
    items = opp.get("items", []) if isinstance(opp, dict) else []
    group = st.get("group") or {}
    decisions = group.get("decisions", [])
    return {
        "run": i,
        "seconds": sec,
        "error": error,
        "profile_ok": bool(profile.get("interests")) and bool(profile.get("region")) and bool(profile.get("availability")),
        "opportunities": len(items),
        "unsourced_shown": sum(1 for it in items if not it.get("source_url")),
        "dropped": opp.get("dropped", {}) if isinstance(opp, dict) else {},
        "regular_meetups": opp.get("regular_meetup_count", 0) if isinstance(opp, dict) else 0,
        "search_queries": len(st.get("search_queries") or []),
        "group_size_with_user": group.get("count_including_user", 0),
        "enough": bool(group.get("enough")),
        "relax_level": group.get("level"),
        "decision_lines": len(decisions),
        "awaiting_approval": st.get("phase") == "awaiting_approval",
        "calendar_written": bool(st.get("calendar_event")),
    }


def summary(rows: list[dict]) -> dict:
    n = len(rows)
    ok = [r for r in rows if not r["error"] and r["awaiting_approval"]]
    secs = sorted(r["seconds"] for r in ok) or [0]
    return {
        "runs": n,
        "success": len(ok),
        "success_rate": f"{len(ok)}/{n}",
        "median_seconds": secs[len(secs) // 2],
        "max_seconds": secs[-1],
        "profile_ok": sum(r["profile_ok"] for r in rows),
        "unsourced_shown_total": sum(r["unsourced_shown"] for r in rows),
        "enough": sum(r["enough"] for r in rows),
        "decision_log_every_relax": all(r["decision_lines"] == (r["relax_level"] or 0) + 1 for r in ok),
        "calendar_written_total": sum(r["calendar_written"] for r in rows),
        "with_search_suggestions": sum(r["search_queries"] > 0 for r in rows),
    }


async def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    runner = InMemoryRunner(agent=root_agent, app_name="hondi")
    rows = []
    print(f"혼디 앞부분 자동 테스트 {n}회 (캘린더 쓰기 없음)\n")
    print("회차 | 시간(초) | 프로필 | 기회 | 출처없음 | 인원 | 완화단계 | 판단기록 | 승인대기 | 오류")
    for i in range(1, n + 1):
        r = await one_run(runner, i)
        rows.append(r)
        print(f"{i:>4} | {r['seconds']:>8} | {'O' if r['profile_ok'] else 'X':^6} | {r['opportunities']:>4} | "
              f"{r['unsourced_shown']:>8} | {r['group_size_with_user']:>4} | {str(r['relax_level']):>8} | "
              f"{r['decision_lines']:>8} | {'O' if r['awaiting_approval'] else 'X':^8} | {r['error'][:40]}")
    s = summary(rows)
    print("\n요약")
    print(f"- 끝까지 성공(승인 대기까지): {s['success_rate']}")
    print(f"- 걸린 시간: 중앙값 {s['median_seconds']}초, 최대 {s['max_seconds']}초")
    print(f"- 프로필 정확(관심사·지역·시간): {s['profile_ok']}/{n}")
    print(f"- 출처 없이 보인 기회: {s['unsourced_shown_total']}건")
    print(f"- 기준 인원 충족: {s['enough']}/{n}")
    print(f"- 조건 완화마다 판단 기록: {'예' if s['decision_log_every_relax'] else '아니오'}")
    print(f"- Google 검색 추천 표시: {s['with_search_suggestions']}/{n}")
    print(f"- 캘린더에 쓴 횟수 (0이어야 함): {s['calendar_written_total']}")
    try:
        await runner.close()  # MCP 연결을 정리해 끝날 때 나오는 'Cancelled via cancel scope' 메시지를 줄인다
    except Exception:  # noqa: BLE001
        pass
    OUT.write_text(json.dumps({"date": datetime.datetime.now().isoformat(timespec="minutes"),
                               "summary": s, "runs": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n저장: {OUT}")


if __name__ == "__main__":
    asyncio.run(main())
