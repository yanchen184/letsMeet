"""引擎切換：/api/engines、X-LLM-Engine header、Claude 分派。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import engine as engine_mod
from app import llm_client
from app.claude_client import ClaudeError, ClaudeTimeoutError
from app.config import LLM_BASE_URL
from app.routes import router


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


@pytest.fixture
def token_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def _set(content: str | None) -> Path:
        p = tmp_path / "claude-oauth-token"
        if content is not None:
            p.write_text(content, encoding="utf-8")
        monkeypatch.setattr(engine_mod, "CLAUDE_TOKEN_FILE", str(p))
        return p

    return _set


class TestResolveEngine:
    def test_missing_token_file_defaults_to_vllm(self, token_file) -> None:
        token_file(None)
        assert engine_mod.default_engine() == "vllm"
        assert engine_mod.resolve_engine(None) == "vllm"
        with pytest.raises(engine_mod.EngineUnavailableError, match="未設定"):
            engine_mod.resolve_engine("claude")

    def test_empty_token_file_is_not_ready(self, token_file) -> None:
        token_file("  \n")
        assert engine_mod.engines()[0] == {"code": "claude", "label": "Claude", "ready": False}

    def test_token_present_defaults_to_claude(self, token_file) -> None:
        token_file("tok-123\n")
        assert engine_mod.claude_token() == "tok-123"
        assert engine_mod.default_engine() == "claude"
        assert engine_mod.resolve_engine("VLLM") == "vllm"

    def test_unknown_engine_rejected(self, token_file) -> None:
        token_file(None)
        with pytest.raises(engine_mod.EngineUnavailableError, match="不支援"):
            engine_mod.resolve_engine("gpt")


class TestEnginesEndpoint:
    def test_payload_without_token(self, client: TestClient, token_file) -> None:
        token_file("")
        resp = client.get("/api/engines")
        assert resp.status_code == 200
        body = resp.json()
        assert body["default"] == "vllm"
        assert [e["code"] for e in body["engines"]] == ["claude", "vllm"]
        assert body["engines"][0]["ready"] is False
        assert body["engines"][1]["ready"] is True

    def test_payload_never_contains_token(self, client: TestClient, token_file) -> None:
        token_file("secret-token-value")
        resp = client.get("/api/engines")
        assert resp.json()["default"] == "claude"
        assert "secret-token-value" not in resp.text


class TestEngineHeader:
    def test_unconfigured_claude_returns_400(self, client: TestClient, token_file) -> None:
        token_file(None)
        for path, body in [
            ("/api/digest", {"transcript": "甲方說交期"}),
            ("/api/minutes", {"transcript": "甲方說交期"}),
            ("/api/title", {"transcript": "甲方說交期"}),
            ("/api/questions", {"transcript": "甲方說交期"}),
            ("/api/chat", {"messages": [{"role": "user", "content": "嗨"}]}),
        ]:
            resp = client.post(path, json=body, headers={"X-LLM-Engine": "claude"})
            assert resp.status_code == 400, path
            assert "未設定" in resp.json()["error"]

    def test_vllm_header_hits_openai_endpoint(
        self, client: TestClient, token_file, httpx_mock
    ) -> None:
        token_file("tok")
        httpx_mock.add_response(
            url=f"{LLM_BASE_URL.rstrip('/')}/chat/completions",
            method="POST",
            json={"choices": [{"message": {"content": "- 重點"}}]},
        )
        resp = client.post(
            "/api/digest", json={"transcript": "甲方說交期"}, headers={"X-LLM-Engine": "vllm"}
        )
        assert resp.status_code == 200
        assert resp.json()["summary"] == "- 重點"

    def test_claude_header_dispatches_to_claude(self, client: TestClient, token_file) -> None:
        token_file("tok")

        async def fake_complete(system: str, user: str) -> str:
            assert user == "甲方說交期"
            return "- Claude 重點"

        with patch("app.claude_client.complete", side_effect=fake_complete):
            resp = client.post(
                "/api/digest",
                json={"transcript": "甲方說交期"},
                headers={"X-LLM-Engine": "claude"},
            )
        assert resp.status_code == 200
        assert resp.json()["summary"] == "- Claude 重點"

    def test_claude_errors_map_to_502_and_504(self, client: TestClient, token_file) -> None:
        token_file("tok")
        for exc, status in [(ClaudeError("boom"), 502), (ClaudeTimeoutError("slow"), 504)]:
            with patch("app.claude_client.complete", side_effect=exc):
                resp = client.post(
                    "/api/minutes",
                    json={"transcript": "甲方說交期"},
                    headers={"X-LLM-Engine": "claude"},
                )
            assert resp.status_code == status

    def test_claude_chat_streams_deltas(self, client: TestClient, token_file) -> None:
        token_file("tok")
        seen: dict[str, str] = {}

        async def fake_stream(system: str, user: str):
            seen["system"], seen["user"] = system, user
            for part in ("你", "好"):
                yield part

        with patch("app.claude_client.stream", side_effect=fake_stream):
            resp = client.post(
                "/api/chat",
                json={"messages": [{"role": "user", "content": "嗨"}]},
                headers={"X-LLM-Engine": "claude"},
            )
        assert resp.status_code == 200
        assert '"delta": "你"' in resp.text and "[DONE]" in resp.text
        assert seen["user"] == "嗨"
        assert "會議現場的 AI 助理" in seen["system"]


def test_flatten_multi_turn_chat() -> None:
    system, prompt = llm_client._flatten_chat_for_claude(
        [
            {"role": "system", "content": "S"},
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "A1"},
            {"role": "user", "content": "Q2"},
        ]
    )
    assert system == "S"
    assert prompt.endswith("使用者：Q1\n\nAI：A1\n\n使用者：Q2")
