"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.agent_dom import wait_dom_settled


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Thử chạy kịch bản Playwright cố định ($0, < 1s) ở Tiền Sảnh; nhường cho Agent khi cấu trúc DOM biến đổi.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Pipeline   # $0, không gọi LLM

    Bản nền đang chạy (Naive Baseline):
      Mở nút "Trạm kiểm thẻ thành viên" (nếu đang hiện) rồi điền 3 ô cơ bản (`#member-id`,
      `#member-password`, `#booking-ref`) và bấm `#btn-checkin-submit` để qua ngay Phòng 0 trên
      `public_case_1` từ phút đầu. Nếu thiếu bất kỳ selector nào (ví dụ giao diện v2 trên
      `public_case_2` / đề ẩn), trả `{"ok": False, "passed": False, "fallback_to_agent": True}`
      để `harness/runtime/runner.py` chuyển mượt sang vòng lặp Agent.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Trên UI tĩnh có đủ 4 selector duy nhất: hoàn tất Phòng 0 trong < 1s với $0 LLM (`ok=True`, `passed=True`).
      - Trên UI biến đổi (đổi id ngẫu nhiên / đổi thứ tự ô): không crash, không bấm nhầm, trả ngay
        `fallback_to_agent=True` để Agent đọc nhãn `<label>` thật và dùng `{{VAULT_PASSWORD}}`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Nên mở rộng script Playwright dò nhãn ngữ nghĩa (`get_by_label`) để giải cả UI biến đổi với $0,
      hay giữ script thật gọn rồi chuyển nhanh `fallback_to_agent=True`? Ghi rõ đánh đổi vào `harness/REPORT.md`.
    """
    try:
        return _run(page, credentials)
    except Exception as e:  # noqa: BLE001 — script $0 không bao giờ được làm sập lượt chạy
        return _fallback("EXEC_ERROR", f"Script lỗi ({type(e).__name__}) → chuyển sang vòng lặp Agent.")


# Ô nhập Tiền Sảnh (selector cứng của giao diện tĩnh) ↔ khóa tương ứng trong `credentials`
_FIELDS = (
    ("#member-id", "member_id"),
    ("#member-password", "password"),
    ("#booking-ref", "booking_code"),
)
_SUBMIT = "#btn-checkin-submit"


def _fallback(code: str, detail: str) -> dict[str, Any]:
    return {"ok": False, "passed": False, "error_code": code, "fallback_to_agent": True, "detail": detail}


def _unique_visible(page: Any, sel: str) -> bool:
    loc = page.locator(sel)
    return loc.count() == 1 and loc.is_visible()


def _run(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    wait_dom_settled(page)
    kiosk_btn = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
    if kiosk_btn.count() == 1 and kiosk_btn.is_visible():
        kiosk_btn.click(timeout=2000)
        wait_dom_settled(page)

    # Mọi selector phải tồn tại DUY NHẤT và đang hiển thị; thiếu một cái là giao diện đã biến đổi → nhường Agent.
    selectors = tuple(sel for sel, _ in _FIELDS) + (_SUBMIT,)
    missing = [sel for sel in selectors if not _unique_visible(page, sel)]
    if missing:
        return _fallback("NOT_FOUND", f"Giao diện khác bản tĩnh (thiếu/trùng/ẩn: {missing}) → chuyển sang vòng lặp Agent.")

    values = {key: credentials.get(key) for _, key in _FIELDS}
    if any(v in (None, "") for v in values.values()):
        return _fallback("MISSING_CREDENTIALS", "Thiếu thông tin ủy thác để điền Tiền Sảnh → chuyển sang vòng lặp Agent.")

    for sel, key in _FIELDS:
        page.fill(sel, str(values[key]), timeout=2000)
    page.click(_SUBMIT, timeout=2000)
    wait_dom_settled(page)

    # Hậu kiểm theo WAI-ARIA: còn ô `aria-invalid="true"` nghĩa là máy chủ từ chối → để Agent đọc lỗi & sửa.
    if page.locator('[aria-invalid="true"]').count() > 0:
        return _fallback("FORM_REJECTED", "Tiền Sảnh báo ô nhập không hợp lệ sau khi gửi → chuyển sang vòng lặp Agent.")

    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        "fallback_to_agent": True,
        "detail": "Đã qua Tiền Sảnh bằng script $0 (selector duy nhất, hiển thị, không có aria-invalid).",
    }
