"""Claude 引擎：透過 Claude Agent SDK 呼叫，token 以 CLAUDE_CODE_OAUTH_TOKEN 傳給 SDK 子程序。

只做純文字生成：不開任何工具、不載入使用者設定、單輪回覆。
"""

from __future__ import annotations

import tempfile
from collections.abc import AsyncIterator

import anyio

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKError,
    ResultMessage,
    StreamEvent,
    TextBlock,
    query,
)

from app.config import CLAUDE_MODEL, CLAUDE_TIMEOUT
from app.engine import claude_token


class ClaudeError(Exception):
    """Claude 呼叫失敗。"""


class ClaudeTimeoutError(ClaudeError):
    """Claude 呼叫逾時。"""


def _options(system: str, *, stream: bool) -> ClaudeAgentOptions:
    token = claude_token()
    if not token:
        raise ClaudeError("Claude token 未設定")
    return ClaudeAgentOptions(
        system_prompt=system,
        tools=[],
        setting_sources=[],
        max_turns=1,
        model=CLAUDE_MODEL or None,
        cwd=tempfile.gettempdir(),
        env={"CLAUDE_CODE_OAUTH_TOKEN": token},
        include_partial_messages=stream,
    )


def _check_result(msg: ResultMessage) -> None:
    if msg.is_error:
        raise ClaudeError(f"Claude 回應錯誤：{msg.subtype} {msg.api_error_status or ''}".strip())


async def complete(system: str, user: str) -> str:
    """單輪生成，回傳完整文字。"""
    parts: list[str] = []
    try:
        with anyio.fail_after(CLAUDE_TIMEOUT):
            async for msg in query(prompt=user, options=_options(system, stream=False)):
                if isinstance(msg, AssistantMessage):
                    parts.extend(b.text for b in msg.content if isinstance(b, TextBlock))
                elif isinstance(msg, ResultMessage):
                    _check_result(msg)
    except TimeoutError as exc:
        raise ClaudeTimeoutError("Claude 回應超時") from exc
    except ClaudeSDKError as exc:
        raise ClaudeError(str(exc)) from exc
    return "".join(parts)


async def stream(system: str, user: str) -> AsyncIterator[str]:
    """單輪生成，逐段 yield 文字 delta。"""
    try:
        with anyio.fail_after(CLAUDE_TIMEOUT):
            async for msg in query(prompt=user, options=_options(system, stream=True)):
                if isinstance(msg, StreamEvent):
                    ev = msg.event
                    if ev.get("type") == "content_block_delta":
                        text = (ev.get("delta") or {}).get("text")
                        if text:
                            yield text
                elif isinstance(msg, ResultMessage):
                    _check_result(msg)
    except TimeoutError as exc:
        raise ClaudeTimeoutError("Claude 回應超時") from exc
    except ClaudeSDKError as exc:
        raise ClaudeError(str(exc)) from exc
