"""Mô-đun [6] — Một bước Agent (`harness/agent/agent_loop.py`) — Owner: Role C.

Hợp đồng: `run_agent_step(snapshot, route, ctx, llm_tools) -> action dict | None` (chỉ chạy ở lượt model thật).
  1. Bộ xử lý tất định theo loại phòng (harness/agent/handlers.py) — trả action => 0 lời gọi model ($0).
  2. Không chắc => 1 lời gọi `llm_tools["call_chat"]` với system prompt = Lớp 1 + khối SKILL.md theo `route.context_id`
     và user prompt = `ctx["compressed_prompt"]` (đầu ra compress_context). Tối đa 3 lời gọi/bước (hạ tầng chặn).
  3. Kết quả sai kiểu/type lạ => None (hạ tầng fallback 1 lượt model chuẩn). Mọi action vẫn qua security_gate.
"""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.types import LLMTools, ModelRoute, Snapshot, StepContext

from harness.agent import handlers as H

VALID_TYPES = {
    "click_ref", "fill_ref", "select_ref", "check_ref", "navigate", "visual_triage_shelf",
    "set_lock_wheels", "request_handoff", "handoff", "wait", "done",
}


def _valid(action: Any) -> dict[str, Any] | None:
    if not isinstance(action, Mapping):
        return None
    act = {k: v for k, v in dict(action).items() if isinstance(k, str)}
    if str(act.get("type") or "") not in VALID_TYPES:
        return None
    act.setdefault("reason", "run_agent_step")
    return act


def run_agent_step(snapshot: Snapshot, route: ModelRoute, ctx: StepContext, llm_tools: LLMTools) -> dict[str, Any] | None:
    """Quyết 1 hành động (Owner: Role C): tất định trước, model sau."""
    route = route or {}  # type: ignore[assignment]
    ctx = ctx if isinstance(ctx, dict) else {}  # type: ignore[assignment]
    tools: Mapping[str, Any] = llm_tools or {}  # type: ignore[assignment]
    try:
        det = _valid(H.decide(snapshot, route, ctx, tools))
    except Exception:  # noqa: BLE001 — bộ xử lý lỗi thì để model quyết
        det = None
    if det is not None:
        return det

    compose = tools.get("compose_system_prompt")
    call_chat = tools.get("call_chat")
    if not callable(call_chat):
        return None
    system_prompt = compose(context_id=route.get("context_id")) if callable(compose) else ""
    user_text = str(ctx.get("compressed_prompt") or "")
    res = call_chat(
        system_prompt=system_prompt,
        user_text=user_text,
        model=str(route.get("model") or ""),
        reasoning_effort=str(route.get("reasoning_effort") or "none"),
        max_output_tokens=route.get("max_output_tokens"),
        temperature=route.get("temperature"),
        send_image=bool(route.get("send_image")),
    )
    parsed = (res or {}).get("parsed") if isinstance(res, Mapping) else None
    return _valid(parsed)
