"""LLM 引擎選擇：claude（Claude Agent SDK）與 vllm（OpenAI 相容 chat completions）。

Claude 的 OAuth token 從 CLAUDE_TOKEN_FILE 讀；檔案不存在或內容空白時 claude 標示未設定，
預設引擎改用 vllm。前端以 X-LLM-Engine header 指定本次請求要用的引擎。
"""

from __future__ import annotations

from pathlib import Path

from app.config import CLAUDE_TOKEN_FILE, LLM_BASE_URL, LLM_LABEL, LLM_MODEL

ENGINE_CLAUDE = "claude"
ENGINE_VLLM = "vllm"


class EngineUnavailableError(ValueError):
    """指定的引擎不存在或尚未設定。"""


def claude_token() -> str:
    if not CLAUDE_TOKEN_FILE:
        return ""
    try:
        return Path(CLAUDE_TOKEN_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def engines() -> list[dict[str, object]]:
    return [
        {"code": ENGINE_CLAUDE, "label": "Claude", "ready": bool(claude_token())},
        {"code": ENGINE_VLLM, "label": LLM_LABEL, "ready": bool(LLM_BASE_URL and LLM_MODEL)},
    ]


def default_engine() -> str:
    return ENGINE_CLAUDE if claude_token() else ENGINE_VLLM


def resolve_engine(requested: str | None) -> str:
    """把請求帶的引擎代碼轉成可用引擎；空值走預設。"""
    code = (requested or "").strip().lower() or default_engine()
    for e in engines():
        if e["code"] != code:
            continue
        if not e["ready"]:
            raise EngineUnavailableError(f"{e['label']} 未設定")
        return code
    raise EngineUnavailableError(f"不支援的模型：{code}")
