# Google 검색 근거(grounding) 처리
# - 출처는 모델 답변이 아니라 grounding 메타데이터에서 코드로 모은다 (제목만 보고 붙이면 '출처 없음'이 뜸).
# - 검색 결과는 저장·캐시하지 않는다. 세션 상태에 이번 실행 동안만 둔다.

from .clock import today_kst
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
    st["off_topic"] = False
    st["interest_registered"] = False
    st["asking"] = False
    st["today"] = today_kst().isoformat()
    return None


PREFIX = {"meetups": "m", "events": "e", "places": "p"}


def make_source_collector(kind: str):
    """탐색 에이전트의 after_model_callback.
    groundingSupports(문장 구간 → 근거 번호)를 보고 답 문장 끝에 [e2] 같은 짧은 출처 번호를 코드로 붙인다.
    번호 → (제목, 주소)는 state['sources_<kind>']에 둔다. 정리 단계는 긴 주소 대신 번호만 옮겨 적는다 (빠르고 정확)."""

    def _collect(callback_context, llm_response) -> Optional[object]:
        gm = getattr(llm_response, "grounding_metadata", None)
        if not gm:
            return None
        st = callback_context.state
        sources = list(st.get(f"sources_{kind}", []))
        by_url = {s["url"]: s["id"] for s in sources}
        ids = []  # grounding_chunks 순서 → 출처 번호
        for chunk in getattr(gm, "grounding_chunks", None) or []:
            web = getattr(chunk, "web", None)
            uri = getattr(web, "uri", None) if web else None
            if not uri:
                ids.append(None)
                continue
            if uri not in by_url:
                sid = f"{PREFIX[kind]}{len(sources) + 1}"
                sources.append({"id": sid, "title": getattr(web, "title", "") or "", "url": uri})
                by_url[uri] = sid
            ids.append(by_url[uri])
        st[f"sources_{kind}"] = sources

        queries = list(st.get("search_queries", []))
        for q in getattr(gm, "web_search_queries", None) or []:
            if q and q not in queries:
                queries.append(q)
        st["search_queries"] = queries

        sep = getattr(gm, "search_entry_point", None)
        html = getattr(sep, "rendered_content", None) if sep else None
        if html:  # 검색 위젯: 화면에 결과와 함께 보여 줘야 한다 (약관)
            widgets = list(st.get("search_widgets", []))
            widgets.append(html)
            st["search_widgets"] = widgets

        # 답 문장 끝에 출처 번호 붙이기 (segment.end_index는 UTF-8 바이트 위치)
        content = getattr(llm_response, "content", None)
        parts = list(getattr(content, "parts", None) or [])
        text = "".join(p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False))
        if not text:
            return None
        raw = text.encode("utf-8")
        inserts: dict[int, set] = {}
        for sup in getattr(gm, "grounding_supports", None) or []:
            seg = getattr(sup, "segment", None)
            end = getattr(seg, "end_index", None) if seg else None
            marks = {ids[i] for i in (getattr(sup, "grounding_chunk_indices", None) or []) if i < len(ids) and ids[i]}
            if end is not None and marks and 0 <= end <= len(raw):
                inserts.setdefault(end, set()).update(marks)
        for end in sorted(inserts, reverse=True):
            mark = " [" + ",".join(sorted(inserts[end])) + "]"
            raw = raw[:end] + mark.encode("utf-8") + raw[end:]
        annotated = raw.decode("utf-8", errors="ignore")
        try:
            from google.genai import types  # noqa: PLC0415
            llm_response.content = types.Content(role=getattr(content, "role", "model") or "model",
                                                 parts=[types.Part(text=annotated)])
            return llm_response
        except Exception:  # noqa: BLE001
            return None

    return _collect


def filter_opportunities(callback_context) -> None:
    """정리 에이전트의 after_agent_callback: 출처 없음·지난 일정·사용자 지역 밖·무관 항목을 코드로 뺀다."""
    st = callback_context.state
    data = st.get("opportunities") or {}
    items = data.get("items", []) if isinstance(data, dict) else []
    by_id = {s["id"]: s for k in KINDS for s in st.get(f"sources_{k}", []) if s.get("id")}
    today = today_kst().isoformat()

    kept, dropped = [], {"출처 없음": 0, "지난 일정": 0, "제주 밖": 0, "무관": 0}
    for it in items:
        if it.get("kind") == "무관":
            dropped["무관"] += 1
        elif str(it.get("source_id") or "").strip("[] ") not in by_id:
            dropped["출처 없음"] += 1
        elif not it.get("in_jeju"):
            dropped["제주 밖"] += 1
        elif it.get("date") and it["date"] < today:
            dropped["지난 일정"] += 1
        else:
            it = dict(it)
            src = by_id[str(it["source_id"]).strip("[] ")]
            it["source_url"] = src["url"]
            it["source_title"] = src.get("title") or "출처"  # 보통 사이트 도메인 (예: jeju.go.kr)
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
