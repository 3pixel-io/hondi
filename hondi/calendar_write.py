# Google Workspace MCP의 '사용자 확인(form elicitation)' 흐름으로 캘린더에 쓴다.
# 공식 안내: https://developers.google.com/workspace/guides/mcp-elicitation
#  1) tools/call 에 params._meta 로 elicitation(form) 지원을 알린다 (서버는 연결 상태를 기억하지 않음).
#  2) 승인이 필요하면 서버가 resultType="input_required" 와 미리보기(message)·선택지(enum/enumNames)·requestState 를 준다.
#  3) 그 미리보기와 선택지를 사용자에게 그대로 보여 주고, 사용자가 고른 값으로 같은 요청을 다시 보낸다.
#  클라이언트가 사용자 대신 승인하지 않는다. 승인 결과를 저장해 두고 재사용하지 않는다.
import json
from typing import Any, Optional

import httpx

URL = "https://calendarmcp.googleapis.com/mcp/v1"
PROTOCOL = "2026-07-28"
META = {
    "io.modelcontextprotocol/protocolVersion": PROTOCOL,
    "io.modelcontextprotocol/clientInfo": {"name": "hondi", "version": "0.1"},
    "io.modelcontextprotocol/clientCapabilities": {"elicitation": {"form": {}}},
}


def _parse(resp: httpx.Response) -> Any:
    if "event-stream" in resp.headers.get("content-type", ""):
        last = None
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                try:
                    last = json.loads(line[5:].strip())
                except ValueError:
                    pass
        return last
    try:
        return resp.json()
    except ValueError:
        return {"error": {"message": resp.text[:300]}}


def _tool_payload(result: dict) -> Any:
    sc = result.get("structuredContent")
    if sc:
        return sc
    for c in result.get("content") or []:
        if c.get("type") == "text":
            try:
                return json.loads(c["text"])
            except ValueError:
                return c["text"]
    return result


async def call_tool(headers: dict, name: str, arguments: dict,
                    request_state: Optional[str] = None, choice: Optional[str] = None) -> dict:
    """도구를 부른다. 반환: {"status": "done"|"input_required"|"error", ...}"""
    params: dict = {"name": name, "arguments": arguments, "_meta": META}
    if request_state is not None:
        params["requestState"] = request_state
        if choice:
            params["inputResponses"] = {"approval_choice": {"action": "accept", "content": {"approval_choice": choice}}}
        else:
            params["inputResponses"] = {"approval_choice": {"action": "decline"}}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    h = {**headers, "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
         "MCP-Protocol-Version": PROTOCOL, "Accept-Language": "ko-KR",
         # 2026-07-28 규격: 본문의 메서드·도구 이름을 헤더에도 같게 적는다 (다르면 -32020 Header mismatch)
         "Mcp-Method": "tools/call", "Mcp-Name": name}
    async with httpx.AsyncClient(timeout=60) as c:
        resp = await c.post(URL, headers=h, json=body)
    msg = _parse(resp) or {}
    if "error" in msg:
        err = msg["error"]
        detail = json.dumps(err.get("data"), ensure_ascii=False) if err.get("data") else ""
        return {"status": "error", "error": f"{err.get('code', resp.status_code)}: {err.get('message', '')} {detail}"[:600]}
    result = msg.get("result") or {}
    if result.get("resultType") == "input_required":
        req = (result.get("inputRequests") or {}).get("approval_choice", {}).get("params", {})
        prop = (req.get("requestedSchema", {}).get("properties") or {}).get("approval_choice", {})
        enum = prop.get("enum") or []
        names = prop.get("enumNames") or enum
        return {
            "status": "input_required",
            "message": req.get("message", ""),
            "question": prop.get("title", ""),
            "choices": [{"value": v, "label": names[i] if i < len(names) else v} for i, v in enumerate(enum)],
            "request_state": result.get("requestState", ""),
        }
    if result.get("isError"):
        return {"status": "error", "error": json.dumps(_tool_payload(result), ensure_ascii=False)[:400]}
    return {"status": "done", "result": _tool_payload(result)}


def match_choice(text: str, choices: list[dict]) -> Optional[str]:
    """사용자 답(번호, 선택지 이름, '허용'/'거절')을 서버가 준 선택지 값으로 바꾼다. 못 알아들으면 None."""
    t = text.strip().lower()
    if t.isdigit() and 1 <= int(t) <= len(choices):
        return choices[int(t) - 1]["value"]
    for ch in choices:
        if ch["label"].lower() in t or ch["value"].lower() == t:
            return ch["value"]
    values = [c["value"] for c in choices]
    if any(w in t for w in ("거절", "안 돼", "취소", "허용 안")) and "DENY_ONCE" in values:
        return "DENY_ONCE"
    if "허용" in t and "ALLOW_ONCE" in values:
        return "ALLOW_ONCE"
    return None
