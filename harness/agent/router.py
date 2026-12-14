"""Mô-đun [4] — Định tuyến model theo loại phòng (`harness/agent/router.py`) — Owner: Role C.

Hợp đồng: `select_model(snapshot, ctx) -> ModelRoute`. KHÔNG dùng screen_index (thứ tự phòng đổi theo đề).
  - Model chat CHỈ được gọi khi handlers.py không tự quyết được (đường chính = $0 token chat), nên
    chọn model đủ mạnh cho nhánh dự phòng không làm tăng chi phí ở đường chính. Số đo (tắt handlers,
    live): gemini-2.5-flash-lite trượt Phòng Mục Lục (không biết bật đèn trước khi đọc kệ);
    gemini-3.5-flash-lite qua 4/4 phòng cả 2 đề công khai, 0 phạt, $0,043–0,060/lượt (< T₀).
  - Bậc 1: gemini-3.5-flash-lite, reasoning none, temperature 0, max_output_tokens nhỏ.
  - Bậc 2 (thất bại liên tiếp >= 2 hoặc model xin nâng cấp): gemini-3.8-flash, reasoning low.
  - `use_visual_decision=True` CHỈ khi trang có giá ảnh (kênh chữ mù) -> runtime mở `visual_triage_shelf`.
  - `send_image` luôn False (ảnh chụp trang tốn tiền; ảnh giá sách đi qua Multimodal Decision).
  - `context_id` = khối SKILL.md theo loại phòng nhận diện bằng cấu trúc; không chắc -> None (nạp cả file).
"""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.models_catalog import cheapest_chat_model, get_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext

from harness.agent import room_kinds as RK

BASE_MODEL = "gemini-3.5-flash-lite"      # bậc 1: nhánh dự phòng thường ngày
UPGRADED_MODEL = "gemini-3.8-flash"        # bậc 2: kẹt liên tiếp
BASE_MAX_TOKENS = 320
UPGRADED_MAX_TOKENS = 700
UPGRADE_AFTER_FAILURES = 2


def _model_id(preferred: str) -> str:
    """Model có trong bảng models_allowed.json; không có thì lùi về model chat rẻ nhất (không bao giờ trả model lạ)."""
    try:
        get_model(preferred, role="any")
        return preferred
    except Exception:  # noqa: BLE001
        return cheapest_chat_model()


SUBGOALS = {
    RK.KIND_LOBBY: "đăng nhập trạm kiểm thẻ bằng uỷ thác + {{VAULT_PASSWORD}}",
    RK.KIND_SHELF: "đọc tờ dặn & chữ số ngăn thẻ, chọn ấn bản bằng visual_triage_shelf, xoay bánh số và mở chốt",
    RK.KIND_CHAMBER: "đọc hồ sơ & quy chế, chọn bao gói/ngăn tủ đúng, bấm xác nhận trong khung kích hoạt",
    RK.KIND_CASHIER: "đọc thẻ ví, điền form từ dữ kiện đã kiểm chứng, đối soát Sổ sau khi gửi, bàn giao OTP",
}


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model/tham số cho bước hiện tại (Owner: Role C)."""
    ctx = ctx or {}  # type: ignore[assignment]
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
    kind = RK.classify(snapshot, memory)
    visual = bool(RK.shelf_images(snapshot))
    try:
        failures = int(ctx.get("consecutive_failures") or 0)
    except (TypeError, ValueError):
        failures = 0
    upgrade = failures >= UPGRADE_AFTER_FAILURES or bool(ctx.get("weak_requested_upgrade"))
    return {
        "model": _model_id(UPGRADED_MODEL if upgrade else BASE_MODEL),
        "reasoning_effort": "low" if upgrade else "none",
        "max_output_tokens": UPGRADED_MAX_TOKENS if upgrade else BASE_MAX_TOKENS,
        "temperature": 0.0,
        "send_image": False,
        "use_visual_decision": visual,
        "context_id": RK.context_for(kind),
        "subgoal": SUBGOALS.get(kind, "quan sát nhãn WAI-ARIA và chọn 1 hành động an toàn"),
        "reason": f"phòng={kind}; giá ảnh={'có' if visual else 'không'}; bậc={'2' if upgrade else '1'}; thất bại liên tiếp={failures}",
    }
