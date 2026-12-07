"""vLLM 呼叫防護：每次都帶 max_tokens、連線／讀取逾時、503／連線錯誤／逾時的有上限指數退避重試。"""

from __future__ import annotations

import json

import httpx
import pytest

from app import config, llm_client
from app.config import LLM_BASE_URL

LLM_URL = f"{LLM_BASE_URL.rstrip('/')}/chat/completions"


def _ok(content: str = "ok") -> dict:
    return {"choices": [{"message": {"content": content}}]}


def _sent_payloads(httpx_mock) -> list[dict]:
    return [json.loads(r.content) for r in httpx_mock.get_requests()]


# ── max_tokens：每個用途都帶上設定值 ──────────────────────────────────────────


@pytest.mark.unit
class TestMaxTokens:
    async def test_summarize_uses_summary_limit(self, httpx_mock) -> None:
        httpx_mock.add_response(url=LLM_URL, json=_ok("- 重點"))
        await llm_client.summarize("甲方說交期提前")
        assert _sent_payloads(httpx_mock)[0]["max_tokens"] == config.LLM_MAX_TOKENS_SUMMARY

    async def test_minutes_uses_minutes_limit(self, httpx_mock) -> None:
        httpx_mock.add_response(url=LLM_URL, json=_ok("## 會議重點"))
        await llm_client.generate_minutes("甲方說交期提前")
        assert _sent_payloads(httpx_mock)[0]["max_tokens"] == config.LLM_MAX_TOKENS_MINUTES

    async def test_action_items_uses_action_items_limit(self, httpx_mock) -> None:
        httpx_mock.add_response(url=LLM_URL, json=_ok('{"items": []}'))
        await llm_client.extract_action_items("小王週五前寄規格書")
        assert (
            _sent_payloads(httpx_mock)[0]["max_tokens"] == config.LLM_MAX_TOKENS_ACTION_ITEMS
        )

    async def test_title_uses_title_limit(self, httpx_mock) -> None:
        httpx_mock.add_response(url=LLM_URL, json=_ok("交期調整"))
        await llm_client.generate_title("甲方說交期提前")
        assert _sent_payloads(httpx_mock)[0]["max_tokens"] == config.LLM_MAX_TOKENS_TITLE

    async def test_questions_uses_questions_limit(self, httpx_mock) -> None:
        httpx_mock.add_response(
            url=LLM_URL, json=_ok('{"questions": [{"q": "驗收標準是？", "why": "沒講"}]}')
        )
        await llm_client.generate_questions("甲方說驗收再看")
        assert _sent_payloads(httpx_mock)[0]["max_tokens"] == config.LLM_MAX_TOKENS_QUESTIONS

    async def test_chat_stream_uses_chat_limit(self, httpx_mock) -> None:
        httpx_mock.add_response(url=LLM_URL, json=_ok("回覆"))
        msgs = [{"role": "user", "content": "對方說什麼？"}]
        assert [d async for d in llm_client.stream_chat(msgs)] == ["回覆"]
        assert _sent_payloads(httpx_mock)[0]["max_tokens"] == config.LLM_MAX_TOKENS_CHAT

    async def test_long_transcript_summary_and_questions_both_capped(self, httpx_mock) -> None:
        httpx_mock.add_response(url=LLM_URL, json=_ok("- 前段摘要"))
        httpx_mock.add_response(
            url=LLM_URL, json=_ok('{"questions": [{"q": "時程？", "why": "沒講"}]}')
        )
        await llm_client.generate_questions("甲" * (llm_client.SUMMARY_TRIGGER_CHARS + 10))
        limits = [p["max_tokens"] for p in _sent_payloads(httpx_mock)]
        assert limits == [config.LLM_MAX_TOKENS_SUMMARY, config.LLM_MAX_TOKENS_QUESTIONS]


# ── 逾時 ─────────────────────────────────────────────────────────────────────


@pytest.mark.unit
class TestTimeout:
    def test_timeout_has_separate_connect_and_read(self) -> None:
        t = llm_client._llm_timeout()
        assert t.connect == config.LLM_CONNECT_TIMEOUT
        assert t.read == config.LLM_TIMEOUT
        assert t.connect < t.read

    async def test_request_carries_timeout(self, httpx_mock) -> None:
        httpx_mock.add_response(url=LLM_URL, json=_ok())
        await llm_client.summarize("內容")
        sent = httpx_mock.get_requests()[0].extensions["timeout"]
        assert sent["connect"] == config.LLM_CONNECT_TIMEOUT
        assert sent["read"] == config.LLM_TIMEOUT

    async def test_stream_request_carries_timeout(self, httpx_mock) -> None:
        httpx_mock.add_response(url=LLM_URL, json=_ok())
        [d async for d in llm_client.stream_chat([{"role": "user", "content": "hi"}])]
        sent = httpx_mock.get_requests()[0].extensions["timeout"]
        assert sent["connect"] == config.LLM_CONNECT_TIMEOUT
        assert sent["read"] == config.LLM_TIMEOUT


# ── 重試 ─────────────────────────────────────────────────────────────────────


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """記錄退避等待秒數（base=1），不真的 sleep。"""
    recorded: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        recorded.append(delay)

    monkeypatch.setattr(llm_client, "LLM_RETRY_BACKOFF_BASE", 1.0)
    monkeypatch.setattr(llm_client.asyncio, "sleep", _fake_sleep)
    return recorded


@pytest.mark.unit
class TestRetry:
    @pytest.mark.parametrize(
        "failure",
        [
            {"status_code": 503},
            {"status_code": 429},
            {"exception": httpx.ConnectError("refused")},
            {"exception": httpx.ConnectTimeout("connect timeout")},
            {"exception": httpx.ReadTimeout("read timeout")},
        ],
        ids=["503", "429", "connect-error", "connect-timeout", "read-timeout"],
    )
    async def test_transient_failure_retried_then_succeeds(
        self, httpx_mock, sleeps, failure
    ) -> None:
        if "exception" in failure:
            httpx_mock.add_exception(failure["exception"], url=LLM_URL)
        else:
            httpx_mock.add_response(url=LLM_URL, status_code=failure["status_code"])
        httpx_mock.add_response(url=LLM_URL, json=_ok("摘要"))

        assert await llm_client.summarize("內容") == "摘要"
        assert len(httpx_mock.get_requests()) == 2
        assert sleeps == [1.0]

    async def test_gives_up_after_max_retries_with_exponential_backoff(
        self, httpx_mock, sleeps
    ) -> None:
        for _ in range(config.LLM_MAX_RETRIES + 1):
            httpx_mock.add_response(url=LLM_URL, status_code=503)

        with pytest.raises(httpx.HTTPStatusError):
            await llm_client.summarize("內容")
        assert len(httpx_mock.get_requests()) == config.LLM_MAX_RETRIES + 1
        assert sleeps == [1.0 * 2**i for i in range(config.LLM_MAX_RETRIES)]

    async def test_timeout_exhausted_raises_timeout(self, httpx_mock, sleeps) -> None:
        for _ in range(config.LLM_MAX_RETRIES + 1):
            httpx_mock.add_exception(httpx.ReadTimeout("read timeout"), url=LLM_URL)
        with pytest.raises(httpx.ReadTimeout):
            await llm_client.summarize("內容")
        assert len(httpx_mock.get_requests()) == config.LLM_MAX_RETRIES + 1

    @pytest.mark.parametrize("status", [400, 401, 404, 422])
    async def test_client_error_not_retried(self, httpx_mock, sleeps, status) -> None:
        httpx_mock.add_response(url=LLM_URL, status_code=status)
        with pytest.raises(httpx.HTTPStatusError):
            await llm_client.summarize("內容")
        assert len(httpx_mock.get_requests()) == 1
        assert sleeps == []

    async def test_stream_retries_503_before_first_delta(self, httpx_mock, sleeps) -> None:
        httpx_mock.add_response(url=LLM_URL, status_code=503)
        httpx_mock.add_response(url=LLM_URL, json=_ok("回覆"))
        out = [d async for d in llm_client.stream_chat([{"role": "user", "content": "hi"}])]
        assert out == ["回覆"]
        assert sleeps == [1.0]

    async def test_stream_not_retried_after_partial_output(self, httpx_mock, sleeps) -> None:
        async def _partial_then_timeout():
            yield 'data: {"choices":[{"delta":{"content":"半"}}]}\n\n'.encode()
            raise httpx.ReadTimeout("read timeout")

        httpx_mock.add_response(
            url=LLM_URL,
            headers={"content-type": "text/event-stream"},
            stream=_AsyncIter(_partial_then_timeout()),
        )
        got: list[str] = []
        with pytest.raises(httpx.ReadTimeout):
            async for d in llm_client.stream_chat([{"role": "user", "content": "hi"}]):
                got.append(d)
        assert got == ["半"]
        assert len(httpx_mock.get_requests()) == 1
        assert sleeps == []


class _AsyncIter(httpx.AsyncByteStream):
    def __init__(self, agen) -> None:
        self._agen = agen

    async def __aiter__(self):
        async for chunk in self._agen:
            yield chunk


# ── 使用者看到的錯誤訊息 ─────────────────────────────────────────────────────


def _status_error(code: int) -> httpx.HTTPStatusError:
    req = httpx.Request("POST", LLM_URL)
    return httpx.HTTPStatusError("err", request=req, response=httpx.Response(code, request=req))


@pytest.mark.unit
class TestDescribeError:
    def test_timeout(self) -> None:
        assert "超時" in llm_client.describe_llm_error(httpx.ReadTimeout("t"))

    @pytest.mark.parametrize("code", [429, 503])
    def test_busy(self, code: int) -> None:
        assert "忙碌" in llm_client.describe_llm_error(_status_error(code))

    def test_connect_error(self) -> None:
        assert "無法連線" in llm_client.describe_llm_error(httpx.ConnectError("x"))

    def test_other_5xx_shows_code(self) -> None:
        assert "HTTP 500" in llm_client.describe_llm_error(_status_error(500))


@pytest.mark.integration
class TestRouteErrorMessages:
    def test_digest_503_exhausted_shows_busy_message(self, httpx_mock) -> None:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.routes import router

        app = FastAPI()
        app.include_router(router)
        for _ in range(config.LLM_MAX_RETRIES + 1):
            httpx_mock.add_response(url=LLM_URL, status_code=503)
        resp = TestClient(app).post("/api/digest", json={"transcript": "甲方說交期"})
        assert resp.status_code == 502
        assert "忙碌" in resp.json()["error"]
