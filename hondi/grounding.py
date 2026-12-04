# Google 검색 근거(grounding) 처리
# - 출처는 모델 답변이 아니라 grounding 메타데이터에서 코드로 모은다 (제목만 보고 붙이면 '출처 없음'이 뜸).
# - 검색 결과는 저장·캐시하지 않는다. 세션 상태에 이번 실행 동안만 둔다.
import datetime
from typing import Optional

KINDS = ("meetups", "events", "places")


def reset_run_state(callback_context) -> None:
    """루트 에이전트 시작 시 이번 실행용 상태를 비운다 (이전 대화의 검색 결과를 쓰지 않도록)."""
    st = callback_context.state
    for k in KINDS:
        st[f"{k}_raw"] = ""
        st[f"sources_{k}"] = []
    st["search_widgets"] = []
    st["search_queries"] = []
    st["opportunities"] = {}
    st["group"] = {}
    st["schedule"] = {}
    st["phase"] = "discover"
    st["approved"] = False
    st["today"] = datetime.date.today().isoformat()
    return None


def make_source_collector(kind: str):
    """탐색 에이전트의 after_model_callback: grounding_chunks에서 (title, url)을 모은다."""

    def _collect(callback_context, llm_response) -> Optional[object]:
        gm = getattr(llm_response, "grounding_metadata", None)
        if not gm:
            return None
        sources = list(callback_context.state.get(f"sources_{kind}", []))
        seen = {s["url"] for s in sources}
        for chunk in getattr(gm, "grounding_chunks", None) or []:
            web = getattr(chunk, "web", None)
            if web and getattr(web, "uri", None) and web.uri not in seen:
                sources.append({"title": getattr(web, "title", "") or "", "url": web.uri})
                seen.add(web.uri)
        callback_context.state[f"sources_{kind}"] = sources

        queries = list(callback_context.state.get("search_queries", []))
        for q in getattr(gm, "web_search_queries", None) or []:
            if q and q not in queries:
                queries.append(q)
        callback_context.state["search_queries"] = queries

        sep = getattr(gm, "search_entry_point", None)
        html = getattr(sep, "rendered_content", None) if sep else None
        if html:  # 검색 위젯: 화면에 결과와 함께 보여 줘야 한다 (약관)
            widgets = list(callback_context.state.get("search_widgets", []))
            widgets.append(html)
            callback_context.state["search_widgets"] = widgets
        return None

    return _collect


def filter_opportunities(callback_context) -> None:
    """정리 에이전트의 after_agent_callback: 출처 없음·지난 일정·제주 밖·무관 항목을 코드로 뺀다."""
    st = callback_context.state
    data = st.get("opportunities") or {}
    items = data.get("items", []) if isinstance(data, dict) else []
    titles = {s["url"]: s.get("title") or "출처" for k in KINDS for s in st.get(f"sources_{k}", [])}
    allowed = set(titles)
    today = datetime.date.today().isoformat()

    kept, dropped = [], {"출처 없음": 0, "지난 일정": 0, "제주 밖": 0, "무관": 0}
    for it in items:
        if it.get("kind") == "무관":
            dropped["무관"] += 1
        elif not it.get("source_url") or it["source_url"] not in allowed:
            dropped["출처 없음"] += 1
        elif not it.get("in_jeju"):
            dropped["제주 밖"] += 1
        elif it.get("date") and it["date"] < today:
            dropped["지난 일정"] += 1
        else:
            it = dict(it)
            it["source_title"] = titles[it["source_url"]]  # 보통 사이트 도메인 (예: jeju.go.kr)
            kept.append(it)

    data = dict(data)
    data["items"] = kept
    data["regular_meetup_count"] = sum(1 for it in kept if it.get("kind") == "모임" and it.get("is_regular"))
    data["dropped"] = {k: v for k, v in dropped.items() if v}
    # 판단 문장은 모델이 필터 전에 쓴 것이라, 출처가 확인된 정기 모임이 0개면 코드가 문장을 고친다
    if data["regular_meetup_count"] == 0:
        data["judgement"] = "관련 커뮤니티와 행사는 있지만, 출처가 확인된 '매주 모이는' 정기 모임은 찾지 못했어요."
    st["opportunities"] = data
    return None
