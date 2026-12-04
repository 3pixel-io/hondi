# 혼디 라우터: 사람 확인(Human-in-the-loop)을 코드로 처리한다.
#  1) 매칭 후 phase=awaiting_approval → 사용자가 "진행"하면 일정 조율·모임 설계 실행
#  2) 캘린더 쓰기 때 Google이 확인을 요구하면 phase=awaiting_google → Google 미리보기·선택지를 그대로 보여 주고
#     사용자가 고른 답으로만 다시 요청한다 (혼디가 대신 허용하지 않음)
#  3) "취소"면 멈추고, 그 밖의 말은 새 요청으로 보고 처음(탐색)부터 한다.
from typing import AsyncGenerator
from urllib.parse import quote_plus

from google.adk.agents import BaseAgent
from google.adk.events import Event, EventActions
from google.genai import types

from .calendar_write import call_tool, match_choice
from .scheduling import calendar_event_from_result

APPROVE_WORDS = ("진행", "네", "예", "응", "좋아", "만들어", "등록", "ok", "yes")
CANCEL_WORDS = ("취소", "아니", "그만", "안 할", "no")
RETRY_WORDS = ("다시", "재시도", "한 번 더")


def _user_text(ctx) -> str:
    content = getattr(ctx, "user_content", None)
    if not content or not content.parts:
        return ""
    return " ".join(p.text for p in content.parts if getattr(p, "text", None)).strip().lower()


def google_prompt(pending: dict) -> str:
    """Google이 보낸 확인 요청을 그대로 보여 준다 (선택지는 서버가 준 것만)."""
    lines = ["**Google 캘린더 확인 요청**", pending.get("question", ""), "", pending.get("message", ""), ""]
    for i, ch in enumerate(pending.get("choices", []), start=1):
        lines.append(f"{i}. {ch['label']}")
    lines.append("")
    lines.append("번호로 답해 주세요. (예: 1)")
    return "\n".join(lines)


def render_report(state: dict) -> tuple[str, str]:
    """캘린더 등록 결과 카드 (모델이 아니라 코드가 실제 결과로 쓴다)."""
    pending = state.get("pending_google") or {}
    if pending:
        return google_prompt(pending), "awaiting_google"
    ev = state.get("calendar_event") or {}
    sch = state.get("schedule") or {}
    if not ev:
        return "**캘린더 등록 결과**: 캘린더에는 아무것도 만들지 않았어요.", "done"
    if ev.get("denied"):
        return "**캘린더 등록 결과**: 허용하지 않으셔서 캘린더에는 만들지 않았어요.", "done"
    if ev.get("ok"):
        when = f"{sch.get('start', '')[:10]} ({sch.get('weekday', '')}) {sch.get('start', '')[11:16]}-{sch.get('end', '')[11:16]}"
        lines = [
            "**캘린더 등록 결과: 등록 완료**",
            f"- 제목: {ev.get('summary', '')}",
            f"- 첫 모임: {when}, 매주 4회",
            f"- 장소: {ev.get('location', '')}",
            f"- 초대: {ev.get('attendees', 0)}명 (데모 참가자, 초대 메일 발송 없음)",
            f"- Meet 링크: {ev['meet']}" if ev.get("meet") else "- Meet 링크: 캘린더 일정에서 확인해 주세요",
        ]
        if ev.get("link"):
            lines.append(f"- 일정 열기: {ev['link']}")
        return "\n".join(lines), "done"
    return ("**캘린더 등록 결과: 실패했어요.** 캘린더에는 아무것도 만들어지지 않았어요.\n"
            f"- 오류: {ev.get('error', '')[:300]}\n"
            "- **다시**라고 답하면 같은 조건으로 한 번 더 등록해 볼게요."), "create_failed"


class HondiRouter(BaseAgent):
    model_config = {"arbitrary_types_allowed": True}

    discover: BaseAgent
    create: BaseAgent

    def __init__(self, name: str, discover: BaseAgent, create: BaseAgent, **kwargs):
        super().__init__(name=name, discover=discover, create=create, sub_agents=[discover, create], **kwargs)

    def _say(self, ctx, text: str, delta: dict) -> Event:
        return Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            branch=ctx.branch,
            content=types.Content(role="model", parts=[types.Part(text=text)]),
            actions=EventActions(state_delta=delta),
        )

    async def _answer_google(self, ctx, text: str) -> AsyncGenerator[Event, None]:
        from workspace_auth import auth_header_provider  # noqa: PLC0415

        state = ctx.session.state
        pending = state.get("pending_google") or {}
        choice = match_choice(text, pending.get("choices", []))
        if choice is None:
            yield self._say(ctx, "선택지 번호로 답해 주세요.\n\n" + google_prompt(pending), {})
            return
        args = pending["args"]
        r = await call_tool(auth_header_provider(), "create_event", args, pending["request_state"], choice)
        new_state = {"schedule": state.get("schedule") or {}, "pending_google": {}}
        if r["status"] == "input_required":
            new_state["pending_google"] = {"args": args, **{k: r[k] for k in ("message", "question", "choices", "request_state")}}
            new_state["calendar_event"] = {}
        elif choice == "DENY_ONCE" or "UserDenied" in str(r.get("error", "")):
            new_state["calendar_event"] = {"ok": False, "denied": True}
        elif r["status"] == "done":
            new_state["calendar_event"] = calendar_event_from_result(r["result"], args)
        else:
            new_state["calendar_event"] = {"ok": False, "error": r.get("error", "")}
        text_out, phase = render_report(new_state)
        delta = {"pending_google": new_state["pending_google"], "calendar_event": new_state["calendar_event"],
                 "phase": phase}
        if phase != "awaiting_google":
            delta["approved"] = False
        yield self._say(ctx, text_out, delta)

    async def _run_async_impl(self, ctx) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        text = _user_text(ctx)
        phase = state.get("phase")

        if phase == "awaiting_google":
            async for event in self._answer_google(ctx, text):
                yield event
            return

        if phase == "awaiting_approval" and any(w in text for w in CANCEL_WORDS):
            yield self._say(ctx, "알겠어요. 캘린더에는 아무것도 만들지 않았어요. 다른 관심사로 다시 찾아 볼까요?",
                            {"phase": "discover", "approved": False})
            return

        start_create = (phase == "awaiting_approval" and len(text) <= 20 and any(w in text for w in APPROVE_WORDS)) or \
                       (phase == "create_failed" and len(text) <= 20 and any(w in text for w in RETRY_WORDS))
        if start_create:
            yield self._say(ctx, "확인했어요. 내 캘린더의 빈 시간과 참가자 시간을 맞춰 볼게요.",
                            {"approved": True, "phase": "scheduling", "schedule": {}, "calendar_event": {},
                             "pending_google": {}})
            async for event in self.create.run_async(ctx):
                yield event
            return

        async for event in self.discover.run_async(ctx):
            yield event


class CalendarReport(BaseAgent):
    """모임 설계 뒤에 실행: Google 확인 요청이 있으면 그대로 보여 주고, 아니면 실제 등록 결과를 보여 준다."""

    async def _run_async_impl(self, ctx) -> AsyncGenerator[Event, None]:
        text, phase = render_report(ctx.session.state)
        delta = {"phase": phase}
        if phase != "awaiting_google":
            delta["approved"] = False
        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            branch=ctx.branch,
            content=types.Content(role="model", parts=[types.Part(text=text)]),
            actions=EventActions(state_delta=delta),
        )


class SearchSuggestions(BaseAgent):
    """Google 검색 근거를 쓴 뒤 검색 추천을 보여 준다 (약관: 검색 결과와 함께 표시).
    adk web은 HTML 위젯을 그릴 수 없어, 실제로 쓴 검색어를 Google 검색 링크로 보여 준다.
    원래 위젯 HTML은 state['search_widgets']에 있다 (혼디 웹 화면에서 그대로 넣을 것)."""

    async def _run_async_impl(self, ctx) -> AsyncGenerator[Event, None]:
        queries = (ctx.session.state.get("search_queries") or [])[:6]
        if not queries:
            return
        links = " · ".join(f"[{q}](https://www.google.com/search?q={quote_plus(q)})" for q in queries)
        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            branch=ctx.branch,
            content=types.Content(role="model", parts=[types.Part(text=f"**Google 검색 추천** (혼디가 찾아본 검색어): {links}")]),
        )
