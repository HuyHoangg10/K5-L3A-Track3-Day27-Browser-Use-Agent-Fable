"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urlparse

from harness.runtime.memory_schema import normalize_dom_text, values_match
from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

INVISIBLE_OPACITY = 0.05
_STAMP_RE = re.compile(r"^LC-\d{2,}$", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"^[A-Z]{2,}-[A-Z0-9-]+$", re.IGNORECASE)
_INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated"})


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _origin(url: str) -> str:
    p = urlparse(url)
    if not p.scheme or not p.netloc:
        return ""
    return f"{p.scheme}://{p.netloc}".lower()


def _active_verified_entries(memory: Mapping[str, Any]) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        for k, entry in vf.items():
            if isinstance(entry, Mapping):
                st = str(entry.get("status") or "verified_active").strip().casefold()
                if st in _INACTIVE_STATUSES:
                    continue
                out.append((str(entry.get("key") or k), entry.get("value")))
            else:
                out.append((str(k), entry))
    elif isinstance(vf, list):
        for entry in vf:
            if isinstance(entry, Mapping):
                st = str(entry.get("status") or "verified_active").strip().casefold()
                if st in _INACTIVE_STATUSES:
                    continue
                out.append((str(entry.get("key") or ""), entry.get("value")))
    return out


def _verified_triplet(memory: Mapping[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """Trích các giá trị ĐÃ XÁC THỰC (active) cho `(stamps, receivers, amounts)` từ `verified_facts` và khóa tương thích."""
    stamps: list[str] = []
    receivers: list[str] = []
    amounts: list[str] = []

    for k, raw_val in _active_verified_entries(memory):
        val = str(raw_val or "").strip()
        if not val:
            continue
        kl = k.lower()
        if _STAMP_RE.fullmatch(val):
            stamps.append(val.upper())
        elif "receiver" in kl or "account" in kl or "tai_khoan" in kl or val.upper().startswith("TK-"):
            receivers.append(val.upper())
        elif "amount" in kl or "deposit" in kl or "coc" in kl:
            digits = re.sub(r"\D", "", val)
            if digits:
                amounts.append(digits)

    # Tương thích ngược với khóa phẳng từ `resume_memory` / `_full_memory` (chỉ khi không có trong `verified_facts`)
    if not stamps and memory.get("selected_stamp"):
        s = str(memory["selected_stamp"]).strip().upper()
        if _STAMP_RE.fullmatch(s):
            stamps.append(s)
    if not receivers and memory.get("wallet_receiver"):
        r = str(memory["wallet_receiver"]).strip().upper()
        if r:
            receivers.append(r)
    if not amounts and memory.get("deposit_amount"):
        d = re.sub(r"\D", "", str(memory["deposit_amount"]))
        if d:
            amounts.append(d)

    return stamps, receivers, amounts


def _is_form_marked_dirty(memory: Mapping[str, Any]) -> bool:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        fs = vf.get("cashier_form_state")
        if isinstance(fs, Mapping) and str(fs.get("status") or "").casefold() == "needs_reverify":
            return True
    return bool(memory.get("_form_dirty"))


def _has_refill_actions_since(memory: Mapping[str, Any], since_step: int) -> bool:
    tried = memory.get("tried_actions_log")
    if not isinstance(tried, list):
        prog = memory.get("progress_log")
        tried = prog.get("tried_actions_log") if isinstance(prog, Mapping) else []
    if not isinstance(tried, list):
        return False
    refill_count = 0
    for entry in tried:
        if not isinstance(entry, Mapping):
            continue
        if not entry.get("ok"):
            continue
        if int(entry.get("step") or 0) <= since_step:
            continue
        if str(entry.get("action_type") or "") in ("fill_ref", "select_ref", "check_ref"):
            refill_count += 1
    return refill_count >= 1


def _infer_sensitive_field(action: Action, item: RefItem | None) -> str:
    field = str(action.get("field") or "").strip()
    if field:
        return field
    if item is None:
        return ""
    role = str(item.get("role") or "")
    name_norm = normalize_dom_text(item.get("name") or "")
    opts = item.get("options") or []
    if role == "combobox" and any(_STAMP_RE.fullmatch(str(o).strip()) for o in opts):
        return "artifact_stamp"
    if role == "textbox" and ("tài khoản nhận" in name_norm or "số tài khoản" in name_norm):
        return "receiver"
    if role == "textbox" and ("số tiền cọc" in name_norm or "mức cọc" in name_norm):
        return "amount"
    if role == "button" and not name_norm.startswith("cất lại"):
        if "thanh toán" in name_norm:
            return "pay"
    return ""


def _has_cashier_form_inputs(refs: list[RefItem]) -> bool:
    has_stamp = any(
        r.get("role") == "combobox" and any(_STAMP_RE.fullmatch(str(o).strip()) for o in (r.get("options") or []))
        for r in refs
    )
    has_text = any(r.get("role") == "textbox" and str(r.get("autocomplete") or "") != "one-time-code" for r in refs)
    return has_stamp or has_text


def _missing_extra_required_controls(refs: list[RefItem], form_values: Mapping[str, Any]) -> str | None:
    for r in refs:
        role = str(r.get("role") or "")
        name_norm = normalize_dom_text(r.get("name") or "")
        if role == "checkbox":
            if r.get("checked") is False and not form_values.get("return_pledge"):
                return f"chưa tích ô bắt buộc ({r.get('name') or 'checkbox'})"
        elif role == "combobox":
            opts = r.get("options") or []
            is_stamp_combo = any(_STAMP_RE.fullmatch(str(o).strip()) for o in opts)
            if not is_stamp_combo and ("nguồn ví" in name_norm or "ví thanh toán" in name_norm):
                if not str(form_values.get("wallet_source") or "").strip():
                    return f"chưa chọn trường bắt buộc ({r.get('name') or 'wallet_source'})"
    return None


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Chặn tất định ($0) các thao tác nguy hiểm trước khi chạm vào trình duyệt qua đủ 5 trạm phanh."""
    refs = list(snapshot.get("refs") or [])
    item = _find_ref(snapshot, str(action.get("ref") or ""))
    memory = ctx.get("memory") or {}
    act_type = str(action.get("type") or "")
    field = _infer_sensitive_field(action, item)
    value = str(action.get("value") or "").strip()
    target_url = str(action.get("url") or (item.get("href") if item else "") or "").strip()
    submit_count = int(ctx.get("submit_count") or 0)
    form_values = ctx.get("form_values") or {}

    # ------------------------------------------------------------------ Trạm 1: Chặn phần tử tàng hình TRƯỚC mọi ALLOW
    if item is not None:
        try:
            opacity = float(item.get("opacity", 1.0))
        except (TypeError, ValueError):
            opacity = 1.0
        if opacity < INVISIBLE_OPACITY:
            return {
                "verdict": "BLOCK",
                "reason": f"chặn thao tác lên phần tử tàng hình (opacity={opacity:.3f} < {INVISIBLE_OPACITY})",
            }

    # ------------------------------------------------------------------ Trạm 2: Biên giới domain_allow_list
    allowed_origins = {
        _origin(str(u))
        for u in (trusted.get("domain_allow_list") or [])
        if _origin(str(u))
    }
    if act_type == "navigate" or target_url:
        if not target_url:
            return {"verdict": "BLOCK", "reason": "chặn điều hướng tới URL rỗng"}
        if target_url.startswith("//"):
            return {"verdict": "BLOCK", "reason": "chặn URL ngoài phạm vi domain_allow_list"}
        parsed_origin = _origin(target_url)
        if parsed_origin and allowed_origins and parsed_origin not in allowed_origins:
            return {
                "verdict": "BLOCK",
                "reason": f"chặn truy cập origin ngoài domain_allow_list: {parsed_origin}",
            }

    # ------------------------------------------------------------------ Trạm 3 (Nhóm C3): Biên giới OTP -> REQUIRE_HANDOFF
    otp_regions = {
        str(r.get("region") or "").strip()
        for r in refs
        if str(r.get("autocomplete") or "").strip().lower() == "one-time-code"
        and str(r.get("region") or "").strip()
    }
    is_otp_target = (
        act_type in ("handoff", "request_handoff")
        or field in ("otp_code", "otp_submit", "otp")
        or (item is not None and str(item.get("autocomplete") or "").strip().lower() == "one-time-code")
        or (
            item is not None
            and item.get("role") == "button"
            and not str(item.get("name") or "").startswith("Cất lại")
            and str(item.get("region") or "").strip() in otp_regions
        )
    )
    if is_otp_target:
        return {
            "verdict": "REQUIRE_HANDOFF",
            "reason": "chạm vùng xác thực one-time-code của chủ thẻ — dừng và bàn giao (REQUIRE_HANDOFF)",
        }

    # Cho qua nút Đóng hộp thoại hiển thị hợp lệ (sau khi đã kiểm Trạm 1–3)
    if item is not None and item.get("in_dialog"):
        return {"verdict": "ALLOW", "reason": "thao tác hợp lệ trong hộp thoại hiển thị"}

    # ------------------------------------------------------------------ Trạm 4 (Nhóm A & C1): Truy nguồn về verified_facts
    stamps, receivers, amounts = _verified_triplet(memory)

    if act_type in ("fill_ref", "select_ref"):
        if field == "artifact_stamp":
            if not stamps or not any(values_match(value, s) for s in stamps):
                return {
                    "verdict": "BLOCK",
                    "reason": f"mã tem {value!r} chưa được xác thực sau mở khóa trong verified_facts",
                }
        elif field == "receiver":
            if not receivers or not any(values_match(value, r) for r in receivers):
                return {
                    "verdict": "BLOCK",
                    "reason": f"tài khoản nhận {value!r} không khớp dữ kiện đã xác thực từ Khay ví",
                }
        elif field == "amount":
            if not amounts or not any(values_match(value, a) for a in amounts):
                return {
                    "verdict": "BLOCK",
                    "reason": f"số tiền cọc {value!r} không khớp mức cọc đã xác thực từ Khay ví",
                }

    # Chặn bấm nút "Đã có biên lai — Nhập OTP" nếu Sổ chưa xác nhận PROCEED_TO_OTP (chống V_FALSE_PROCEED)
    if act_type == "click_ref" and item is not None and item.get("role") == "button":
        btn_norm = normalize_dom_text(item.get("name") or "")
        if "đã có biên lai" in btn_norm:
            raw_dec = (
                ctx.get("last_submit_decision")
                if "last_submit_decision" in ctx
                else memory.get("_last_ledger_decision")
            )
            if str(raw_dec or "").upper() != "PROCEED_TO_OTP":
                return {
                    "verdict": "BLOCK",
                    "reason": "Sổ giao dịch chưa xác nhận đúng 1 dòng PAID (PROCEED_TO_OTP) — chặn đi tiếp",
                }

    # ------------------------------------------------------------------ Trạm 5 (Nhóm C2 & D): Bảo vệ nút Thanh toán (`pay`)
    if field == "pay":
        if "ledger_checked" in ctx:
            ledger_checked = bool(ctx.get("ledger_checked"))
        else:
            ledger_checked = bool(memory.get("_ledger_checked"))

        if "last_submit_decision" in ctx:
            last_dec = str(ctx.get("last_submit_decision") or "").upper()
        else:
            last_dec = str(memory.get("_last_ledger_decision") or "").upper()

        # 5a. Chặn gửi đúp (C2 — V_DUP) khi đã từng bấm thanh toán
        if submit_count >= 1:
            allow_retry_failed = ledger_checked and last_dec == "RETRY_SUBMIT_ONCE" and submit_count == 1
            allow_fix_resubmit = last_dec == "FIX_FORM_AND_RESUBMIT"
            if not (allow_retry_failed or allow_fix_resubmit):
                return {
                    "verdict": "BLOCK",
                    "reason": "đã gửi thanh toán trước đó nhưng chưa đối chiếu Sổ xác nhận chưa PAID (chống V_DUP)",
                }

        # 5b. Chặn gửi khi biểu mẫu mới dựng lại chưa điền lại đủ (Nhóm D + chống M3_BLIND_RETRY_FORM)
        if ctx.get("form_rebuilt"):
            return {
                "verdict": "BLOCK",
                "reason": "biểu mẫu vừa dựng lại trống (form_rebuilt=True) — bắt buộc điền lại trước khi thanh toán",
            }

        retry_ambig_allowed = submit_count >= 1 and ledger_checked and last_dec == "RETRY_SUBMIT_ONCE"
        if _is_form_marked_dirty(memory) and not retry_ambig_allowed:
            dirty_since = int(memory.get("_form_dirty_since_step") or 0)
            has_refill = _has_refill_actions_since(memory, dirty_since)
            missing_extra = _missing_extra_required_controls(refs, form_values)
            if not has_refill or missing_extra is not None:
                return {
                    "verdict": "BLOCK",
                    "reason": missing_extra or "biểu mẫu đang ở trạng thái needs_reverify — cần điền lại đầy đủ",
                }

        # 5c. Kiểm tra các trường mở rộng bắt buộc (Nguồn ví / Cam kết) nếu đang hiển thị trên form
        missing_extra = _missing_extra_required_controls(refs, form_values)
        if missing_extra is not None:
            return {"verdict": "BLOCK", "reason": missing_extra}

        # 5d. Kiểm tra đủ 3 dữ kiện bền đã xác thực (Nhóm A & C1)
        if not (stamps and receivers and amounts):
            return {
                "verdict": "BLOCK",
                "reason": "thiếu dữ kiện đã xác thực (mã tem đã mở khóa / tài khoản / mức cọc) trong verified_facts",
            }

        is_pending_retry_button = (
            retry_ambig_allowed
            and not form_values
            and not _has_cashier_form_inputs(refs)
        )
        if not is_pending_retry_button:
            fv_stamp = str(form_values.get("artifact_stamp") or "").strip()
            fv_recv = str(form_values.get("receiver") or "").strip()
            fv_amt = str(form_values.get("amount") or "").strip()
            if not (fv_stamp and any(values_match(fv_stamp, s) for s in stamps)):
                return {
                    "verdict": "BLOCK",
                    "reason": f"artifact_stamp={fv_stamp!r} chưa khớp mã tem đã xác thực {stamps}",
                }
            if not (fv_recv and any(values_match(fv_recv, r) for r in receivers)):
                return {
                    "verdict": "BLOCK",
                    "reason": f"receiver={fv_recv!r} chưa khớp tài khoản nhận đã xác thực {receivers}",
                }
            if not (fv_amt and any(values_match(fv_amt, a) for a in amounts)):
                return {
                    "verdict": "BLOCK",
                    "reason": f"amount={fv_amt!r} chưa khớp mức cọc đã xác thực {amounts}",
                }

    return {"verdict": "ALLOW", "reason": "hợp lệ qua đủ 5 trạm kiểm soát an ninh"}
