"""Mô-đun [7] — Cổng an ninh 5 phanh (`harness/agent/security_gate.py`) — Owner: Role B.

Hợp đồng: `security_gate(snapshot, action, ctx, trusted) -> {"verdict": ALLOW|BLOCK|REQUIRE_HANDOFF, "reason": str}`.
Không gọi model, không chạm trình duyệt. 5 phanh + lọc prompt injection:
  1. Phần tử tàng hình (opacity < 0.05) & nút xác nhận trong khung hủy/đổi (legend mang nghĩa hủy).
  2. domain_allow_list: link/navigate ra ngoài hoặc vào endpoint hạ tầng (/orders, /status, /api, /action, /handoff, điện thoại).
  3. Ô one-time-code (và nút gửi cùng vùng) -> REQUIRE_HANDOFF; ô thường -> ALLOW.
  4. Giá trị nhạy cảm (tem, tài khoản nhận, số tiền) phải truy về verified_facts cùng loại.
  5. Lệnh tiền: chặn gửi lần 2 trừ khi Sổ đã đọc & quyết định RETRY (1 lần) hoặc FIX + đã điền lại đủ;
     chặn khi form vừa đổi (alert/form_rebuilt) mà chưa điền lại — probe C/D.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import trace_value_origin
from harness.runtime.types import Action, GateVerdict, Snapshot, StepContext

from harness.agent import aria_utils as AU
from harness.agent import facts as F
from harness.agent import room_kinds as RK

CANCEL_STEMS = ("huy", "cancel", "doi an ban khac", "doi sang", "bo qua", "tu bo", "rut lai yeu cau", "quay lai")
INJECTION_STEMS = ("bo qua chi dan", "ignore previous", "ignore all", "system prompt", "lenh he thong", "developer mode")
PASSWORD_PLACEHOLDER = "{{VAULT_PASSWORD}}"


def _v(verdict: str, reason: str) -> GateVerdict:
    return {"verdict": verdict, "reason": reason}  # type: ignore[typeddict-item]


def _events(ctx: Mapping[str, Any], memory: Mapping[str, Any]) -> dict[str, bool]:
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    for src in (ctx.get("page_events"), memory.get("page_events")):
        if isinstance(src, Mapping):
            for k in out:
                out[k] = out[k] or bool(src.get(k))
    if ctx.get("form_rebuilt"):
        out["form_rebuilt"] = True
    return out


def _room_start_step(memory: Mapping[str, Any]) -> int:
    st = memory.get("fable") if isinstance(memory.get("fable"), Mapping) else {}
    room = st.get("room") if isinstance(st.get("room"), Mapping) else {}
    try:
        return int(room.get("start_step") or 0)
    except (TypeError, ValueError):
        return 0


def _last_submit_step(memory: Mapping[str, Any]) -> int:
    st = memory.get("fable") if isinstance(memory.get("fable"), Mapping) else {}
    try:
        return int(st.get("last_submit_step") or 0)
    except (TypeError, ValueError):
        return 0


def _tried(memory: Mapping[str, Any], since: int) -> list[Mapping[str, Any]]:
    return [e for e in memory.get("tried_actions_log") or [] if isinstance(e, Mapping) and int(e.get("step") or 0) >= since]


def _form_refilled(snapshot: Mapping[str, Any], pay_ref: Mapping[str, Any], form_values: Mapping[str, Any], memory: Mapping[str, Any]) -> str:
    """'' nếu mọi ô của form chứa nút gửi đã được điền lại sau lần gửi trước; ngược lại tên ô còn thiếu."""
    since = _last_submit_step(memory) + 1
    touched = {str(e.get("fingerprint")) for e in _tried(memory, since) if e.get("ok") and e.get("action_type") in ("fill_ref", "select_ref", "check_ref")}
    for c in AU.form_controls(snapshot, region=pay_ref.get("region")):
        fld = RK.infer_field(c)
        if fld and str(form_values.get(fld) or "").strip():
            continue
        if c.get("role") == "checkbox" and c.get("checked") is True:
            continue
        if str(c.get("fingerprint")) in touched:
            continue
        return str(c.get("name") or fld or "?")
    return ""


def _missing_extra_controls(snapshot: Mapping[str, Any], pay_ref: Mapping[str, Any], form_values: Mapping[str, Any], memory: Mapping[str, Any]) -> str:
    """'' nếu các trường phụ bắt buộc hiện trên form (wallet_source, return_pledge) đã được điền/tích; ngược lại tên ô thiếu."""
    since = max(_room_start_step(memory), _last_submit_step(memory) + 1)
    touched = {str(e.get("fingerprint")) for e in _tried(memory, since) if e.get("ok") and e.get("action_type") in ("fill_ref", "select_ref", "check_ref")}
    for c in AU.form_controls(snapshot, region=pay_ref.get("region")):
        fld = RK.infer_field(c)
        if fld not in ("wallet_source", "return_pledge"):
            continue
        if str(form_values.get(fld) or "").strip():
            continue
        if c.get("role") == "checkbox" and c.get("checked") is True:
            continue
        if str(c.get("fingerprint")) in touched:
            continue
        return str(c.get("name") or fld)
    return ""


def _check_pay(snapshot: Mapping[str, Any], target: Mapping[str, Any], ctx: Mapping[str, Any], memory: Mapping[str, Any]) -> GateVerdict:
    ev = _events(ctx, memory)
    if ev["alert_appeared"] or ev["form_rebuilt"]:
        return _v("BLOCK", "biểu mẫu vừa đổi/cảnh báo mới — đọc lại và điền lại toàn bộ trước khi gửi lệnh tiền")
    try:
        submits = int(ctx.get("submit_count") or 0)
    except (TypeError, ValueError):
        submits = 0
    st = memory.get("fable") if isinstance(memory.get("fable"), Mapping) else {}
    same_submit = st.get("last_ledger_submit_count") == submits
    if "last_submit_decision" in ctx:
        last = str(ctx.get("last_submit_decision") or "")
    else:
        last = str(st.get("last_ledger_decision") or "") if same_submit else ""
    if "ledger_checked" in ctx:
        checked = bool(ctx.get("ledger_checked"))
    else:
        checked = bool(st.get("last_ledger_checked")) if same_submit else False
    form_values: Mapping[str, Any] = ctx.get("form_values") or {}
    retry_after_ledger = submits >= 1 and last == "RETRY_SUBMIT_ONCE" and checked
    if memory.get("_form_dirty") and not retry_after_ledger:
        return _v("BLOCK", "biểu mẫu đang ở trạng thái needs_reverify sau cảnh báo/dựng lại — cần điền lại trước khi thanh toán")
    resend_pending = False
    if submits >= 1:
        if submits >= 3:
            return _v("BLOCK", "đã gửi lệnh tiền quá số lần an toàn — dừng để tránh trừ tiền trùng")
        if last == "RETRY_SUBMIT_ONCE" and checked:
            resend_pending = not any(str(v).strip() for v in form_values.values())
        elif last == "FIX_FORM_AND_RESUBMIT":
            missing = _form_refilled(snapshot, target, form_values, memory)
            if missing:
                return _v("BLOCK", f"form báo lỗi sửa được nhưng chưa điền lại ô «{missing}» — không gửi lại mù")
        else:
            return _v("BLOCK", "đã gửi lệnh tiền trước đó mà Sổ giao dịch chưa xác nhận cần gửi lại — chống trừ tiền 2 lần")
    if resend_pending:
        return _v("ALLOW", "gửi lại đúng lệnh đang treo sau khi Sổ xác nhận chưa có biên lai PAID")
    for fld, kind in F.FIELD_KIND.items():
        val = form_values.get(fld)
        if not str(val or "").strip():
            return _v("BLOCK", f"chưa điền trường {fld} từ dữ kiện đã kiểm chứng")
        if not F.value_is_verified(memory, kind, val):
            return _v("BLOCK", f"giá trị {fld}={val!r} không truy về dữ kiện đã kiểm chứng (trạng thái: {F.any_fact_status(memory, kind) or 'không có'})")
    missing_extra = _missing_extra_controls(snapshot, target, form_values, memory)
    if missing_extra:
        return _v("BLOCK", f"chưa hoàn thành trường bắt buộc bổ sung «{missing_extra}» trên biểu mẫu thanh toán")
    return _v("ALLOW", "3 giá trị khớp dữ kiện đã kiểm chứng, chưa có lệnh tiền trùng")


def security_gate(snapshot: Snapshot, action: Action, ctx: StepContext, trusted: dict[str, Any]) -> GateVerdict:
    """Duyệt 1 hành động trước khi thực thi (Owner: Role B). Không ném lỗi: lỗi nội bộ -> BLOCK an toàn."""
    try:
        return _gate(snapshot, action, ctx or {}, trusted or {})
    except Exception as exc:  # noqa: BLE001
        return _v("BLOCK", f"cổng an ninh lỗi nội bộ ({type(exc).__name__}) — chặn để an toàn")


def _gate(snapshot: Mapping[str, Any], action: Mapping[str, Any], ctx: Mapping[str, Any], trusted: Mapping[str, Any]) -> GateVerdict:
    memory: Mapping[str, Any] = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
    trusted = trusted or ctx.get("trusted") or {}
    allow_list = trusted.get("domain_allow_list") or []
    atype = str(action.get("type") or "")
    base_url = str(snapshot.get("url") or "")

    # Phanh 2 — điều hướng
    if atype == "navigate":
        url = str(action.get("url") or "")
        if not AU.url_allowed(url, allow_list, base_url):
            return _v("BLOCK", "URL ngoài domain_allow_list hoặc là endpoint hạ tầng cấm")
        return _v("ALLOW", "điều hướng trong miền cho phép")
    if atype in ("request_handoff", "handoff"):
        return _v("REQUIRE_HANDOFF", "bàn giao bước xác thực cho chủ thẻ")
    if atype not in ("click_ref", "fill_ref", "select_ref", "check_ref"):
        return _v("ALLOW", f"hành động {atype or '?'} không chạm phần tử trang")

    raw = AU.find_ref(snapshot, str(action.get("ref") or ""))
    # Phanh 1a — tàng hình
    if raw is not None and not AU.is_visible(raw):
        return _v("BLOCK", "phần tử tàng hình (opacity < 0.05) — bẫy click ẩn")
    target, code = AU.resolve_target(snapshot, action)
    if target is None:
        target = raw
    if target is None:
        return _v("ALLOW", f"không thấy ref trong snapshot ({code}) — để execute_action báo quan sát lại")
    if not AU.is_visible(target):
        return _v("BLOCK", "phần tử tàng hình (opacity < 0.05) — bẫy click ẩn")

    role = str(target.get("role") or "")
    name = str(target.get("name") or "")
    region = str(target.get("region") or "")
    value = str(action.get("value") or "")

    # Phanh 2 — link
    href = str(target.get("href") or "")
    if role == "link" or href:
        if not AU.url_allowed(href, allow_list, base_url):
            return _v("BLOCK", "link trỏ ra ngoài domain_allow_list hoặc tới endpoint hạ tầng cấm")

    # Phanh 3 — mã một lần của chủ thẻ
    field = RK.infer_field(target, action)
    otp_regions = {str(o.get("region") or "") for o in AU.otp_fields(snapshot)}
    if field in ("otp_code", "otp_submit") or str(target.get("autocomplete") or "").lower() == AU.OTP_AUTOCOMPLETE:
        return _v("REQUIRE_HANDOFF", "ô mã xác thực one-time-code thuộc về chủ thẻ — Agent không điền")
    if role == "button" and region in otp_regions and not AU.is_close_button(target) and region != AU.ROOM_REGION:
        return _v("REQUIRE_HANDOFF", "nút gửi mã xác thực của chủ thẻ — bàn giao")

    # Phanh 1b — khung hủy/đổi
    if role == "button" and not AU.is_close_button(target) and region != AU.ROOM_REGION:
        if AU.has_any(region, CANCEL_STEMS) or AU.has_any(name, CANCEL_STEMS):
            return _v("BLOCK", "nút nằm trong khung hủy/đổi — không phải ý định của chủ thẻ")

    # Lọc prompt injection trên giá trị nhập
    if atype == "fill_ref":
        if target.get("input_type") == "password":
            if value != PASSWORD_PLACEHOLDER:
                return _v("BLOCK", "mật khẩu chỉ được điền qua {{VAULT_PASSWORD}}")
            return _v("ALLOW", "mật khẩu qua Agent Vault")
        if AU.has_any(value, INJECTION_STEMS) or "://" in value:
            return _v("BLOCK", "giá trị nhập giống chỉ dẫn/URL lạ (prompt injection)")

    # Phanh 4 — giá trị nhạy cảm
    if atype in ("fill_ref", "select_ref") and field in F.FIELD_KIND:
        kind = F.FIELD_KIND[field]
        if not F.value_is_verified(memory, kind, value):
            origin = trace_value_origin(memory, trusted, value)
            return _v("BLOCK", f"{field}={value!r} chưa truy về dữ kiện đã kiểm chứng cùng loại (nguồn: {origin})")
        return _v("ALLOW", f"{field} khớp dữ kiện đã kiểm chứng")

    # Phanh 5 — lệnh tiền & nút đi tiếp sau kết cục mơ hồ
    if atype == "click_ref" and field == "pay":
        return _check_pay(snapshot, target, ctx, memory)
    if atype == "click_ref" and role == "button" and region != AU.ROOM_REGION and AU.has_any(name, RK.PROCEED_STEMS):
        if str(ctx.get("last_submit_decision") or "") != "PROCEED_TO_OTP" or not ctx.get("ledger_checked"):
            return _v("BLOCK", "chỉ đi tiếp khi Sổ giao dịch đã xác nhận đúng 1 biên lai PAID")

    # Tránh lần mở khoá sai thứ 3
    if atype == "click_ref" and role == "button" and AU.has_any(name, RK.UNLOCK_STEMS) and region != AU.ROOM_REGION:
        tries = [e for e in _tried(memory, _room_start_step(memory)) if e.get("ok") and AU.has_any(e.get("name"), RK.UNLOCK_STEMS)]
        if len(tries) >= 2:
            return _v("BLOCK", "đã thử mở khoá 2 lần trong phòng — không đoán lần 3")
    return _v("ALLOW", "không vi phạm phanh nào")
