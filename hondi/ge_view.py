# Gemini Enterprise 화면 정리 (F-06)
# 혼디 웹 앱은 서버가 내부 메시지를 걸러 카드로 보여 준다. Gemini Enterprise는 에이전트가 낸 글을 전부 보여 주므로,
# 여기서 내부 단계(프로필 JSON, 검색 원문, 정리 JSON)의 글을 빼고 사람이 읽을 요약을 대신 넣는다.
#  - 상태값(state_delta)은 이벤트가 위로 올라오기 전에 이미 계산되므로, 글만 빼도 다음 단계는 그대로 돈다.
#  - HONDI_GE_AUTH_ID가 있을 때(= Agent Runtime 배포판)만 켜진다. 웹 앱·로컬은 바뀌지 않는다.
import os
from urllib.parse import urlparse

HIDE = {"profile", "explore_meetups", "explore_events", "explore_places", "organize"}
KIND_ICON = {"모임": "👥", "행사": "📅", "장소": "📍"}


def enabled() -> bool:
    return bool(os.getenv("HONDI_GE_AUTH_ID", "").strip())


def hide_internal(event) -> None:
    """내부 단계 이벤트의 글을 지운다 (상태값·근거 정보는 그대로 둔다)."""
    if getattr(event, "author", "") in HIDE and getattr(event, "content", None) is not None:
        event.content = None


def _sources(state) -> dict:
    out = {}
    for kind in ("meetups", "events", "places"):
        for s in state.get(f"sources_{kind}", []) or []:
            if isinstance(s, dict) and s.get("id"):
                out[s["id"]] = s
    return out


def _host(url: str, title: str) -> str:
    # 근거 주소는 Google 중계 주소라서, 제목(보통 사이트 이름)을 먼저 쓴다
    return title or urlparse(url).netloc or "출처"


def opportunities_text(state) -> str:
    """프로필 한 줄 + 판단 + 찾은 것 최대 4개(출처 링크). 찾은 것이 없으면 빈 문자열."""
    opp = state.get("opportunities") or {}
    items = opp.get("items", []) if isinstance(opp, dict) else []
    if not items and not (isinstance(opp, dict) and opp.get("judgement")):
        return ""
    prof = state.get("profile") or {}
    lines = []
    if isinstance(prof, dict) and prof.get("interests"):
        bits = ["·".join(prof.get("interests", []))]
        bits += [x for x in (prof.get("region"), "·".join(prof.get("availability") or []), prof.get("recurring")) if x]
        lines.append("**이렇게 이해했어요** " + " / ".join(bits))
        lines.append("")
    lines.append("**찾아본 결과** " + (opp.get("judgement") or ""))
    src = _sources(state)
    seen, shown = [], 0
    for it in items:
        if not isinstance(it, dict) or shown >= 4:
            continue
        key = (it.get("title") or "").split("(")[0].strip()
        if key and any(key.startswith(k) or k.startswith(key) for k in seen):  # 같은 곳이 이름만 조금 달라 두 번 나오는 것 빼기
            continue
        seen.append(key)
        shown += 1
        head = f"{KIND_ICON.get(it.get('kind'), '•')} **{it.get('title', '')}**"
        meta = " · ".join(x for x in (it.get("date"), it.get("place")) if x)
        s = src.get(it.get("source_id") or "")
        link = f" — [{_host(s.get('url', ''), s.get('title', ''))}]({s['url']})" if s and s.get("url") else ""
        lines.append(f"- {head}" + (f" ({meta})" if meta else "") + link)
    return "\n".join(lines)


def group_text(state) -> str:
    """함께할 사람과 조건을 넓힌 기록 (매칭 결과가 있을 때만)."""
    g = state.get("group") or {}
    members = g.get("members") or []
    if not members:
        return ""
    names = " · ".join(
        f"{m.get('display_name', '?')}({m.get('region', '')}{', 온라인' if m.get('mode') == '온라인' else ''})" for m in members
    )
    lines = [f"**함께할 사람** {names} — 사용자 포함 {g.get('count_including_user', len(members) + 1)}명 (가상 참가자)"
             + (f" · 희망자가 더 있어 {g.get('waiting_more')}명은 다음 모임 대기" if g.get("waiting_more") else "")]
    decisions = g.get("decisions") or []
    if len(decisions) > 1:  # 조건을 넓혔을 때만 이유를 보여 준다
        lines.append("")
        lines.append("**판단 기록** (사람이 모자라 조건을 넓혔어요)")
        for i, d in enumerate(decisions, start=1):
            lines.append(f"{i}. {d.get('observed', '')} → {d.get('action', '')}")
    return "\n".join(lines)


def is_final_text(event) -> bool:
    content = getattr(event, "content", None)
    parts = getattr(content, "parts", None) or []
    return any(getattr(p, "text", None) for p in parts) and not any(getattr(p, "function_call", None) for p in parts)


def space(event) -> None:
    """Gemini Enterprise는 연달아 온 메시지를 줄바꿈 없이 이어 붙인다. 글 앞에 빈 줄을 넣어 문단을 나눈다."""
    content = getattr(event, "content", None)
    for p in getattr(content, "parts", None) or []:
        t = getattr(p, "text", None)
        if t and not getattr(p, "thought", False):
            if not t.startswith("\n"):
                p.text = "\n\n" + t
            return
