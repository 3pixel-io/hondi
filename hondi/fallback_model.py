# 대체 모델 (PRD 8절 가용성) + 느린 호출 줄이기
#  1) 주 모델 호출이 HEDGE_SEC(기본 20초) 안에 안 오면, 같은 요청을 대체 모델에도 보내고 먼저 온 답을 쓴다 (나머지는 취소).
#     보통 검색 호출은 8~15초라 이 경우는 가끔만 생긴다. 응답 없이 멈추는 호출 때문에 60초 이상 기다리던 문제를 막는다.
#  2) 주 모델이 429·503(호출 한도)이면 대체 모델로 바로 다시 부르고, 2분 동안은 대체 모델만 쓴다 (같은 기다림 반복 방지).
#  3) 호출 하나는 최대 CALL_TIMEOUT(기본 60초). 대체 모델이 없으면 같은 모델로 한 번 더 부른다.
import asyncio
import logging
import os
import time
from typing import AsyncGenerator

from google.adk.models.google_llm import Gemini

log = logging.getLogger("hondi.model")
COOLDOWN = 120
HEDGE_SEC = float(os.getenv("HONDI_HEDGE_SEC", "20"))
CALL_TIMEOUT = float(os.getenv("HONDI_CALL_TIMEOUT", "60"))
_SWITCH = {"at": -1e9}  # 호출 한도로 전환된 시각 (모듈 공용: 모든 단계가 함께 대체 모델을 쓴다)


def _overloaded(e: BaseException) -> bool:
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    text = str(e)
    return code in (429, 503) or "RESOURCE_EXHAUSTED" in text or "UNAVAILABLE" in text


class FallbackGemini(Gemini):
    fallback_model: str = ""

    async def _collect(self, llm_request, stream: bool) -> list:
        return [r async for r in Gemini.generate_content_async(self, llm_request, stream)]

    def _copy_for(self, llm_request, model: str):
        # 두 호출이 같은 요청 객체를 함께 고치지 않게 얕게 복사하고, 설정·대화 목록만 따로 둔다
        # (깊은 복사는 MCP 도구 연결까지 복사하려 해서 쓰지 않는다)
        req = llm_request.model_copy()
        req.model = model
        if getattr(llm_request, "config", None) is not None:
            req.config = llm_request.config.model_copy(deep=True)
        req.contents = list(llm_request.contents or [])
        return req

    async def _race(self, llm_request, stream: bool) -> list:
        """주 모델을 부르고, HEDGE_SEC 안에 안 오면 대체 모델도 불러 먼저 온 답을 쓴다."""
        name = llm_request.model or self.model
        primary = asyncio.create_task(self._collect(llm_request, stream))
        tasks = {primary: name}
        try:
            done, _ = await asyncio.wait({primary}, timeout=HEDGE_SEC)
            if not done:
                hedge_model = self.fallback_model
                log.warning("[model] %s 응답이 %s초 넘게 없어 %s 에도 같이 보냄", name, HEDGE_SEC, hedge_model)
                tasks[asyncio.create_task(self._collect(self._copy_for(llm_request, hedge_model), stream))] = hedge_model
            deadline = time.monotonic() + CALL_TIMEOUT
            pending, last_error = set(tasks), None
            while pending:
                done, pending = await asyncio.wait(pending, timeout=max(0.1, deadline - time.monotonic()),
                                                   return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    raise TimeoutError(f"model call timed out after {CALL_TIMEOUT}s")
                for t in done:
                    if t.exception() is None:
                        if tasks[t] != name:
                            log.warning("[model] %s 답을 씀", tasks[t])
                        return t.result()
                    last_error = t.exception()
                    if tasks[t] == name and _overloaded(last_error):
                        raise last_error  # 호출 한도: 아래에서 대체 모델로 바로 전환
            raise last_error or RuntimeError("model call failed")
        finally:
            for t in tasks:
                if not t.done():
                    t.cancel()

    async def generate_content_async(self, llm_request, stream: bool = False) -> AsyncGenerator:
        fb = self.fallback_model
        if fb and time.monotonic() - _SWITCH["at"] < COOLDOWN:  # 호출 한도 직후: 대체 모델만
            req = self._copy_for(llm_request, fb)
            for resp in await asyncio.wait_for(self._collect(req, stream), timeout=CALL_TIMEOUT):
                yield resp
            return
        try:
            if fb:
                result = await self._race(llm_request, stream)
            else:
                result = await asyncio.wait_for(self._collect(llm_request, stream), timeout=CALL_TIMEOUT)
        except (TimeoutError, asyncio.TimeoutError):
            if fb:
                raise
            log.warning("[model] %s 응답이 %s초 넘게 없어 같은 모델로 한 번 더 부름", self.model, CALL_TIMEOUT)
            result = await asyncio.wait_for(self._collect(llm_request, stream), timeout=CALL_TIMEOUT)
        except Exception as e:  # noqa: BLE001
            if not (fb and _overloaded(e)):
                raise
            _SWITCH["at"] = time.monotonic()
            log.warning("[model] %s 호출 한도(%s) → %s 로 전환 (%s초 동안)", self.model, type(e).__name__, fb, COOLDOWN)
            result = await asyncio.wait_for(self._collect(self._copy_for(llm_request, fb), stream), timeout=CALL_TIMEOUT)
        for resp in result:
            yield resp
