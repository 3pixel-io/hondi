# 캘린더 호출에 붙일 로그인 정보(Authorization 헤더)를 고른다.
#  - Gemini Enterprise(F-06): 사용자가 Gemini Enterprise에서 동의하면, 그 사용자의 토큰이 대화 상태에
#    '승인 이름_숫자'(예: hondi-calendar_0) 키로 들어온다(교안 Day6 방식). 승인 이름 = HONDI_GE_AUTH_ID. 그 토큰을 써서 '쓰는 사람 본인의 캘린더'에 만든다.
#  - 혼디 웹 앱(Cloud Run)·로컬: 토큰이 상태에 없으므로 기존처럼 .secrets/ 의 캠프 계정 토큰을 쓴다.
import os
import re


def _auth_id() -> str:
    return os.getenv("HONDI_GE_AUTH_ID", "").strip()


def _as_dict(state) -> dict:
    if hasattr(state, "to_dict"):
        try:
            return state.to_dict()
        except Exception:  # noqa: BLE001
            pass
    return state if isinstance(state, dict) else {}


def user_token(state) -> str:
    """대화 상태에서 Gemini Enterprise 사용자 토큰을 찾는다. 없으면 빈 문자열.
    교안 방식: 키가 '승인이름_숫자'. 예전 방식(승인이름, temp:승인이름)도 함께 본다."""
    auth_id = _auth_id()
    if not auth_id or state is None:
        return ""
    keys = [auth_id, f"temp:{auth_id}"]
    pattern = re.compile(rf"^(temp:)?{re.escape(auth_id)}_\d+$")
    keys += sorted(k for k in _as_dict(state) if isinstance(k, str) and pattern.match(k))
    for key in keys:
        try:
            tok = state.get(key)
        except Exception:  # noqa: BLE001 - 상태 객체 종류가 달라도 조용히 넘어간다
            tok = None
        if isinstance(tok, str) and tok:
            return tok
    return ""


def calendar_headers(state=None) -> dict[str, str]:
    tok = user_token(state)
    if tok:
        return {"Authorization": f"Bearer {tok}"}
    from workspace_auth import auth_header_provider  # noqa: PLC0415 (토큰 파일이 없는 환경에서는 여기서만 실패)
    return auth_header_provider()


def header_provider(readonly_context=None) -> dict[str, str]:
    """ADK McpToolset의 header_provider: 호출마다 대화 상태를 보고 헤더를 고른다."""
    return calendar_headers(getattr(readonly_context, "state", None))
