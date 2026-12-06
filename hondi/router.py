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

from . import ge_view
from . import meetings
from .clock import today_label
from .calendar_write import call_tool, match_choice
from .guards import SAFETY_REPLY, is_safety_request
from .scheduling import calendar_event_from_result, schedule_from_candidate

APPROVE_WORDS = ("진행", "네", "예", "응", "좋아", "만들어", "등록", "ok", "yes")
CANCEL_WORDS = ("취소", "아니", "그만", "안 할", "no")
RETRY_WORDS = ("다시", "재시도", "한 번 더")
JOIN_WORDS = ("참여만", "참가만", "모임장은 안", "모임장 안", "기다릴", "대기할")
from .meetings import add_wait, cancel_wait  # noqa: E402,F401  (참여 대기 목록: 찾기 단계의 관심 등록과 같은 목록)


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


def slot_prompt(sch: dict) -> str:
    """5번 안에 못 맞췄을 때: 코드가 고른 가장 가까운 후보 2개를 보여 주고 고르게 한다."""
    lines = ["**5번 안에 모두가 되는 시간을 찾지 못했어요.** 가장 가까운 후보 2개 중에서 골라 주세요.", ""]
    for i, c in enumerate(sch.get("candidates", []), start=1):
        lines.append(f"{i}. {c['label']}")
    lines += ["", "안 되는 분은 온라인 참여나 다음 회차로 안내할게요. 번호로 답해 주세요. (취소도 돼요)"]
    return "\n".join(lines)


def match_slot(text: str, candidates: list[dict]) -> int | None:
    t = text.strip()
    for i in range(len(candidates)):
        if t in (str(i + 1), f"{i + 1}번") or (i == 0 and "첫" in t) or (i == 1 and "두" in t):
            return i
    return None


def render_report(state: dict) -> tuple[str, str]:
    """캘린더 등록 결과 카드 (모델이 아니라 코드가 실제 결과로 쓴다)."""
    pending = state.get("pending_google") or {}
    if pending:
        return google_prompt(pending), "awaiting_google"
    ev = state.get("calendar_event") or {}
    sch = state.get("schedule") or {}
    if not ev and sch.get("ok") is False and sch.get("candidates"):
        return slot_prompt(sch), "choose_slot"
    if not ev and sch.get("no_windows"):   # 캘린더 빈 시간을 못 읽음 (연결 오류 등): '다시'로 같은 조건 재시도
        return ("**캘린더 등록 결과**: 빈 시간을 읽지 못해 캘린더에는 아무것도 만들지 않았어요.\n"
                "- **다시**라고 답하면 같은 조건으로 한 번 더 시간을 맞춰 볼게요."), "create_failed"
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
            (f"- 함께하는 사람: {ev.get('attendees', 0)}명 (캘린더에는 모임장 일정만 등록)" if ev.get("no_guests") else f"- 초대: {ev.get('attendees', 0)}명 (초대 메일 발송 없음)"),
            f"- Meet 링크: {ev['meet']}" if ev.get("meet") else "- Meet 링크: 캘린더 일정에서 확인해 주세요",
        ]
        if ev.get("follow_up"):
            lines.append(f"- 후속 확인: {ev['follow_up']}, 출석·만족도를 여쭤보고 다음 주제를 제안해요")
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
        from .calendar_auth import calendar_headers  # noqa: PLC0415

        state = ctx.session.state
        pending = state.get("pending_google") or {}
        choice = match_choice(text, pending.get("choices", []))
        if choice is None:
            yield self._say(ctx, "선택지 번호로 답해 주세요.\n\n" + google_prompt(pending), {})
            return
        args = pending["args"]
        r = await call_tool(calendar_headers(state), "create_event", args, pending["request_state"], choice)
        new_state = {"schedule": state.get("schedule") or {}, "pending_google": {}}
        if r["status"] == "input_required":
            new_state["pending_google"] = {"args": args, **{k: r[k] for k in ("message", "question", "choices", "request_state")}}
            new_state["calendar_event"] = {}
        elif choice == "DENY_ONCE" or "UserDenied" in str(r.get("error", "")):
            new_state["calendar_event"] = {"ok": False, "denied": True}
        elif r["status"] == "done":
            new_state["calendar_event"] = calendar_event_from_result(r["result"], args, state.get("calendar_owner", ""), state.get("guest_n"))
            new_state["open_meeting_id"] = meetings.register(state, new_state["calendar_event"], meetings.owner_of_state(state, ctx.session.id))["id"]   # 열린 모임으로 기록
        else:
            new_state["calendar_event"] = {"ok": False, "error": r.get("error", "")}
        text_out, phase = render_report(new_state)
        delta = {"pending_google": new_state["pending_google"], "calendar_event": new_state["calendar_event"],
                 "phase": phase}
        if new_state.get("open_meeting_id"):
            delta["open_meeting_id"] = new_state["open_meeting_id"]
        if phase != "awaiting_google":
            delta["approved"] = False
        yield self._say(ctx, text_out, delta)

    async def _choose_slot(self, ctx, text: str) -> AsyncGenerator[Event, None]:
        sch = ctx.session.state.get("schedule") or {}
        if any(w in text for w in CANCEL_WORDS):
            yield self._say(ctx, "알겠어요. 캘린더에는 아무것도 만들지 않았어요.", {"phase": "discover", "approved": False})
            return
        i = match_slot(text, sch.get("candidates", []))
        if i is None:
            yield self._say(ctx, "후보 번호로 답해 주세요.\n\n" + slot_prompt(sch), {})
            return
        picked = schedule_from_candidate(sch, sch["candidates"][i])
        yield self._say(ctx, f"{i + 1}번 시간으로 첫 모임을 만들게요.",
                        {"approved": True, "phase": "scheduling", "schedule": picked, "calendar_event": {},
                         "pending_google": {}})
        for agent in self.create.sub_agents[1:]:  # 일정은 정해졌으니 모임 설계 → 등록 결과만
            async for event in agent.run_async(ctx):
                yield event

    async def _run_async_impl(self, ctx) -> AsyncGenerator[Event, None]:
        # 지시문의 '오늘'을 메시지마다 한국 날짜로 (서버 시작 때 한 번 정하면 며칠 켜 둘 때 어긋남)
        ctx.session.state["today_label"] = today_label()
        ge = ge_view.enabled()
        async for event in self._route(ctx):
            if ge:
                ge_view.space(event)  # Gemini Enterprise: 메시지 사이 문단 나누기
            yield event

    async def _route(self, ctx) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        text = _user_text(ctx)
        phase = state.get("phase")
        if state.get("profile_override"):   # 화면에서 조건을 고쳐 다시 찾기: 어느 단계였든 찾기부터 새로
            phase = "discover"

        if phase != "awaiting_google" and is_safety_request(text):  # 안전 요청은 모델에 묻지 않고 거절
            yield self._say(ctx, SAFETY_REPLY, {})
            return

        if phase == "awaiting_google":
            async for event in self._answer_google(ctx, text):
                yield event
            return

        if phase == "choose_slot":
            async for event in self._choose_slot(ctx, text):
                yield event
            return

        if phase == "join_open":   # 이미 열린 모임이 있음: 참여 신청만 (모임장 선택지 없음)
            m = state.get("open_match") or {}
            if any(w in text for w in ("신청", "참여", "갈게", "네", "응", "좋아")) and not any(w in text for w in CANCEL_WORDS):
                r = meetings.join(m.get("id", ""), "", meetings.owner_of_state(state, ctx.session.id))
                if r["ok"]:
                    j = r["meeting"]
                    if r.get("status") == "accepted":   # Gemini Enterprise: 수락 화면이 없어 신청 즉시 확정
                        head = ("이미 참여한 모임이에요." if r.get("already") else f"**{j['title']}** 모임에 참여했어요.")
                        body = f"{head} (지금 {j['count']}명 / 최대 {j['max_size']}명)"
                    else:
                        head = ("이미 신청한 모임이에요." if r.get("already") else f"**{j['title']}** 모임에 참여 신청을 보냈어요.")
                        body = (f"{head} **모임을 연 분이 수락하면 참여가 확정**되고 캘린더 초대가 가요. "
                                f"24시간 안에 답이 없으면 신청이 풀리고 자리는 다음 분께 넘어가요. "
                                f"(지금 확정 {j['count']}명 / 최대 {j['max_size']}명)")
                    yield self._say(ctx, body,
                                    {"phase": "discover", "role": "joined", "joined_meeting": {**j, "my_app": r.get("status", "pending")}})
                elif r["reason"] == "full":
                    entry = add_wait(state.get("profile") or {}, "short", meetings.owner_of_state(state, ctx.session.id))
                    yield self._say(ctx, "그 사이 자리가 다 찼어요. 참여 대기 목록에 올려 둘게요. 자리가 나면 알려 드려요.",
                                    {"phase": "discover", "role": "member", "interest_registered": True, "waitlist_entry": entry})
                elif r["reason"] in ("blocked", "removed"):   # 안전: 신고가 쌓였거나 이 모임에서 내보내진 사람
                    yield self._say(ctx, "이 모임에는 지금 참여 신청을 할 수 없어요. 혼디는 함께하는 분들의 신고를 바탕으로 "
                                         "참여를 제한하고 있어요.", {"phase": "discover", "open_match": {}})
                else:
                    yield self._say(ctx, "그 모임이 닫혔어요. 새로 찾아 볼까요?", {"phase": "discover"})
                return
            skipped = list(state.get("declined_open") or []) + ([m["id"]] if m.get("id") else [])
            meetings.decline_open(m.get("id", ""), meetings.owner_of_state(state, ctx.session.id))   # 자리가 나도 이 모임 초대는 안 보냄
            if (state.get("group") or {}).get("enough"):   # 시간이 안 맞아 거절했을 수 있음 → 따로 열거나 대기
                yield self._say(ctx, "알겠어요. 이 모임에는 신청하지 않았어요. 함께할 분들은 모여 있으니 "
                                     "**다른 시간으로 새로 열거나** 대기할 수 있어요.",
                                {"phase": "awaiting_approval", "open_match": {}, "declined_open": skipped, "role": "host_choice"})
            else:
                yield self._say(ctx, "알겠어요. 이 모임에는 신청하지 않았어요.",
                                {"phase": "discover", "open_match": {}, "declined_open": skipped})
            return

        if (state.get("role") == "member" and ("모임장" in text or "열래요" in text)
                and phase in ("discover", "awaiting_approval")):   # 역할 바꾸기: 참여 대기 → 모임장 (캘린더는 다음 '진행'에서)
            entry = state.get("waitlist_entry") or {}
            if entry.get("id"):
                cancel_wait(entry["id"])
            yield self._say(ctx, "좋아요! 검색은 다시 하지 않고, 지금 기다리는 분들로 바로 다시 맞춰 볼게요.",
                            {"role": "host_pending", "approved": False, "waitlist_entry": {}, "interest_registered": False})
            matching = next((a for a in self.discover.sub_agents if a.name == "matching"), None)
            if matching is not None:   # 대기 명단·참가자로 매칭만 다시 (그사이 취소·새로 온 사람 반영)
                async for event in matching.run_async(ctx):
                    yield event
            async for event in self._offer_open(ctx):   # 그사이 같은 모임이 먼저 열렸으면 참여 신청으로
                yield event
            return

        if phase == "awaiting_approval" and any(w in text for w in JOIN_WORDS):   # 모임장은 맡지 않고 참여 대기
            entry = add_wait(state.get("profile") or {}, "chose", meetings.owner_of_state(state, ctx.session.id))
            yield self._say(ctx, "참여 대기 목록에 올렸어요. 누군가 같은 관심사로 모임을 열면 혼디가 초대해 드릴게요. "
                                 "캘린더에는 아무것도 만들지 않았어요.",
                            {"phase": "discover", "approved": False, "interest_registered": True, "role": "member",
                             "waitlist_entry": entry})
            return

        if phase == "awaiting_approval" and any(w in text for w in CANCEL_WORDS):
            yield self._say(ctx, "알겠어요. 캘린더에는 아무것도 만들지 않았어요. 다른 관심사로 다시 찾아 볼까요?",
                            {"phase": "discover", "approved": False})
            return

        start_create = (phase == "awaiting_approval" and len(text) <= 20 and any(w in text for w in APPROVE_WORDS)) or \
                       (phase == "create_failed" and len(text) <= 20 and any(w in text for w in RETRY_WORDS))
        if start_create and phase == "awaiting_approval":
            m = meetings.find_open(state.get("profile") or {}, meetings.owner_of_state(state, ctx.session.id), state.get("declined_open") or [])
            if m and m.get("seats_left", 0) > 0:   # 그사이 다른 사람이 같은 모임을 먼저 열었음 → 두 번 열지 않음
                yield self._say(ctx, f"방금 같은 조건의 모임 **{m['title']}**이(가) 먼저 열렸어요. 새로 열지 않고 "
                                     "그 모임에 **참여 신청**할 수 있어요. (신청 / 취소)",
                                {"phase": "join_open", "open_match": m})
                return
        if start_create:
            g = state.get("group") or {}
            delta = {"approved": True, "phase": "scheduling", "schedule": {}, "calendar_event": {}, "pending_google": {}}
            if phase == "awaiting_approval":   # 원하는 인원 (모임을 여는 사람이 고름, 코드가 최소~최대 안으로 맞춤)
                delta["target_size"] = meetings.clamp_target(text, g)
            yield self._say(ctx, "확인했어요. 내 캘린더의 빈 시간과 참가자 시간을 맞춰 볼게요.", delta)
            async for event in self.create.run_async(ctx):
                yield event
            return

        if not ge_view.enabled():
            async for event in self.discover.run_async(ctx):
                yield event
            async for event in self._offer_open(ctx):
                yield event
            return

        # Gemini Enterprise: 내부 단계 글은 빼고, 찾은 결과·함께할 사람을 사람이 읽는 요약으로 보여 준다
        said_found = said_group = False
        async for event in self.discover.run_async(ctx):
            author = getattr(event, "author", "")
            state = ctx.session.state
            if not said_found and author in ("search_suggestions", "matching"):
                said_found = True
                found = ge_view.opportunities_text(state)
                if found:
                    yield self._say(ctx, found, {})
            if not said_group and author == "matching" and ge_view.is_final_text(event):
                said_group = True
                who = ge_view.group_text(state)
                if who:
                    yield self._say(ctx, who, {})
            ge_view.hide_internal(event)
            yield event
        async for event in self._offer_open(ctx):
            yield event

    async def _offer_open(self, ctx) -> AsyncGenerator[Event, None]:
        """찾기가 끝난 뒤: 같은 조건으로 이미 열린 모임이 있으면, 새 모임장 대신 그 모임 참여를 먼저 권한다."""
        state = ctx.session.state
        if state.get("off_topic") or state.get("asking"):
            return
        m = meetings.find_open(state.get("profile") or {}, meetings.owner_of_state(state, ctx.session.id), state.get("declined_open") or [])
        if not m:
            return
        if m["seats_left"] <= 0:
            yield self._say(ctx, f"같은 조건의 모임 **{m['title']}**이(가) 이미 열려 있지만 자리가 다 찼어요. "
                                 "아래에서 새로 열거나 참여 대기를 골라 주세요.", {})
            return
        yield self._say(ctx, f"같은 조건으로 **이미 열린 모임**이 있어요: **{m['title']}** · 매주 {m['weekday']} {m['time']} · "
                             f"{m['place'] or '장소 확정 전'} · 남은 자리 {m['seats_left']}명. 이미 열린 모임이라 새로 열지 않고, "
                             "참여하려면 **신청**, 아니면 **취소**라고 해 주세요.",
                        {"phase": "join_open", "open_match": m})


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
