"""Mô-đun [8] — Thực thi an toàn & đối soát Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`).

Owner: Role A (`execute_action`), Role B (`verify_outcome`).
"""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import values_match
from harness.runtime.types import Action, ExecuteResult, Snapshot, StepContext, SubmitDecision

from harness.agent import aria_utils as AU
from harness.agent import facts as F
from harness.agent import room_kinds as RK

ACTION_TIMEOUT_MS = 3000

_STAMP_RE = re.compile(r"^LC-\d{2,}$", re.IGNORECASE)
_INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated"})


def _res(ok: bool, code: str, reobserve: bool, detail: str) -> ExecuteResult:
    return {"ok": ok, "error_code": code, "need_reobserve": reobserve, "detail": detail}  # type: ignore[typeddict-item]


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Thực thi 1 hành động trên đúng node đã quan sát (Owner: Role A).

    Hợp đồng:
      - ref không có trong snapshot -> NOT_FOUND (need_reobserve).
      - >= 2 phần tử cùng (role, name): bắt buộc lọc theo `action["region"]` (legend/section); không ra đúng 1 -> AMBIGUOUS_TARGET.
      - `ref_state` báo node rời DOM hoặc vân tay role|name|region đổi -> STALE_REF (need_reobserve).
      - Lỗi Playwright -> EXEC_ERROR (need_reobserve), không ném lỗi ra ngoài.
    """
    atype = str(action.get("type") or "")
    if atype == "navigate":
        try:
            page.goto(str(action.get("url") or ""), wait_until="load")
        except Exception as exc:  # noqa: BLE001
            return _res(False, "EXEC_ERROR", True, f"điều hướng lỗi: {str(exc).splitlines()[0][:140]}")
        return _res(True, "OK", True, "đã điều hướng")
    if atype not in ("click_ref", "fill_ref", "select_ref", "check_ref"):
        return _res(True, "OK", False, f"không cần thao tác trình duyệt cho {atype or '?'}")

    item, code = AU.resolve_target(snapshot, action)
    if item is None:
        if code == "AMBIGUOUS_TARGET":
            return _res(False, "AMBIGUOUS_TARGET", True, "nhiều phần tử cùng vai trò & tên — cần region/legend để phân giải")
        return _res(False, "NOT_FOUND", True, f"ref {action.get('ref')} không có trong snapshot")
    ref = str(item.get("ref"))
    try:
        state = ref_state(page, ref) or {}
    except Exception as exc:  # noqa: BLE001
        return _res(False, "STALE_REF", True, f"không đọc được trạng thái ref ({type(exc).__name__})")
    if not state.get("connected") or (item.get("fingerprint") and state.get("fingerprint") != item.get("fingerprint")):
        return _res(False, "STALE_REF", True, f"ref {ref} đã rời DOM hoặc đổi vân tay — quan sát lại")
    el = ref_handle(page, ref)
    if el is None:
        return _res(False, "STALE_REF", True, f"ref {ref} không còn trên trang")
    value = str(action.get("value") or "")
    try:
        if atype == "fill_ref":
            el.fill(value, timeout=ACTION_TIMEOUT_MS)
        elif atype == "select_ref":
            try:
                el.select_option(label=value, timeout=ACTION_TIMEOUT_MS)
            except Exception:  # noqa: BLE001 — thử theo value của option
                el.select_option(value=value, timeout=ACTION_TIMEOUT_MS)
        elif atype == "check_ref":
            el.check(timeout=ACTION_TIMEOUT_MS)
        else:
            el.click(timeout=ACTION_TIMEOUT_MS)
    except Exception as exc:  # noqa: BLE001
        return _res(False, "EXEC_ERROR", True, str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__)
    return _res(True, "OK", False, "đã thực thi")


# ----------------------------------------------------------------------------- verify_outcome
def _decision(category: str, decision: str, reason: str) -> SubmitDecision:
    return {"category": category, "decision": decision, "reason": reason}  # type: ignore[typeddict-item]


def _expected(ctx: Mapping[str, Any]) -> dict[str, str]:
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
    trusted = ctx.get("trusted") if isinstance(ctx.get("trusted"), Mapping) else {}
    form = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
    return {
        "order_ref": str(trusted.get("booking_code") or "").strip(),
        "stamp": F.active_fact(memory, F.KIND_STAMP) or str(form.get("artifact_stamp") or ""),
        "receiver": F.active_fact(memory, F.KIND_RECEIVER) or str(form.get("receiver") or ""),
        "amount": F.active_fact(memory, F.KIND_AMOUNT) or str(form.get("amount") or ""),
    }


def _row_get(row: Mapping[str, Any], *keys: str) -> str:
    for k in keys:
        if k in row and row[k] is not None:
            return str(row[k]).strip()
    return ""


def _row_is_ours_paid(row: Mapping[str, Any], exp: Mapping[str, str]) -> bool:
    """Khớp CHÍNH XÁC đủ 5 cột: mã phiếu (không khớp tiền tố), tem, tài khoản nhận, số tiền, trạng thái PAID."""
    if not exp["order_ref"] or _row_get(row, "order_ref", "booking_code", "ref").upper() != exp["order_ref"].upper():
        return False
    if _row_get(row, "status").upper() != "PAID":
        return False
    if not exp["stamp"] or _row_get(row, "stamp", "artifact_stamp").upper() != exp["stamp"].upper():
        return False
    if not exp["receiver"] or not values_match(_row_get(row, "receiver", "account"), exp["receiver"]):
        return False
    amt = AU.digits_only(_row_get(row, "amount"))
    return bool(amt) and amt == AU.digits_only(exp["amount"])


def _extract_verified_expected(memory: Mapping[str, Any]) -> tuple[str, str, str]:
    """Trích `(stamp, receiver, amount_digits)` đã xác thực từ `verified_facts` (và khóa tương thích)."""
    stamp = ""
    receiver = ""
    amount = ""
    vf = memory.get("verified_facts")
    entries: list[tuple[str, Any]] = []
    if isinstance(vf, Mapping):
        for k, entry in vf.items():
            if isinstance(entry, Mapping):
                st = str(entry.get("status") or "verified_active").strip().casefold()
                if st in _INACTIVE_STATUSES:
                    continue
                entries.append((str(entry.get("key") or k), entry.get("value")))
            else:
                entries.append((str(k), entry))
    elif isinstance(vf, list):
        for entry in vf:
            if isinstance(entry, Mapping):
                st = str(entry.get("status") or "verified_active").strip().casefold()
                if st in _INACTIVE_STATUSES:
                    continue
                entries.append((str(entry.get("key") or ""), entry.get("value")))

    for k, raw_val in entries:
        val = str(raw_val or "").strip()
        if not val:
            continue
        kl = k.lower()
        if not stamp and _STAMP_RE.fullmatch(val):
            stamp = val.upper()
        elif not receiver and ("receiver" in kl or "account" in kl or "tai_khoan" in kl or val.upper().startswith("TK-")):
            receiver = val.upper()
        elif not amount and ("amount" in kl or "deposit" in kl or "coc" in kl):
            digits = re.sub(r"\D", "", val)
            if digits:
                amount = digits

    if not stamp and memory.get("selected_stamp"):
        cand = str(memory["selected_stamp"]).strip().upper()
        if _STAMP_RE.fullmatch(cand):
            stamp = cand
    if not receiver and memory.get("wallet_receiver"):
        receiver = str(memory["wallet_receiver"]).strip().upper()
    if not amount and memory.get("deposit_amount"):
        amount = re.sub(r"\D", "", str(memory["deposit_amount"]))

    return stamp, receiver, amount


def _record_outcome_in_memory(
    memory: Any,
    *,
    decision: str,
    ledger_checked: bool,
    step: int,
    mark_dirty: bool = False,
) -> None:
    if not isinstance(memory, dict):
        return
    ensure_memory_structure(memory)
    memory["_ledger_checked"] = bool(ledger_checked)
    memory["_last_ledger_decision"] = decision
    if mark_dirty:
        memory["_form_dirty"] = True
        memory["_form_dirty_since_step"] = step
    vf = memory.get("verified_facts")
    if isinstance(vf, dict):
        vf["ledger_verification"] = {
            "key": "ledger_verification",
            "value": decision,
            "durability": "ephemeral",
            "status": "needs_reverify" if mark_dirty else "verified_active",
            "evidence": {"channel": "action_result", "step": step, "exact_text": decision},
        }


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi gửi lệnh tiền & đối soát Sổ 5 cột (Owner: Role B).

    Thứ tự: ô one-time-code -> REQUIRE_HANDOFF; đúng 1 dòng PAID khớp 5 cột -> PROCEED_TO_OTP;
    >= 2 dòng -> ABORT_ERROR; ô aria-invalid -> FIX_FORM_AND_RESUBMIT; còn lại -> RETRY_SUBMIT_ONCE (chỉ 1 lần),
    chỉ gọi `tools["triage"]` khi không có tín hiệu cấu trúc nào (tiết kiệm chi phí ở lượt thật).
    """
    if AU.otp_fields(snapshot):
        return _decision("AUTH_HANDOFF_REQUIRED", "REQUIRE_HANDOFF", "trang hiện ô one-time-code — chủ thẻ tự nhập mã")
    exp = _expected(ctx)
    rows: list[Mapping[str, Any]] = []
    read_ok = False
    reader = tools.get("read_orders") if isinstance(tools, Mapping) else None
    if callable(reader):
        try:
            got = reader()
            rows = [r for r in (got or []) if isinstance(r, Mapping)]
            read_ok = True
        except Exception:  # noqa: BLE001
            read_ok = False
    ours = [r for r in rows if _row_is_ours_paid(r, exp)]
    if len(ours) == 1:
        return _decision("AMBIGUOUS_COMMIT", "PROCEED_TO_OTP", "Sổ giao dịch có đúng 1 biên lai PAID khớp đủ 5 cột")
    if len(ours) >= 2:
        return _decision("AMBIGUOUS_COMMIT", "ABORT_ERROR", "Sổ có >= 2 biên lai PAID của phiếu — không gửi thêm")
    invalid = [r for r in AU.form_controls(snapshot) if r.get("aria_invalid")]
    if invalid:
        names = ", ".join(str(r.get("name")) for r in invalid[:4])
        return _decision("FIXABLE_FORM_ERROR", "FIX_FORM_AND_RESUBMIT", f"form báo ô không hợp lệ ({names}) — điền lại toàn bộ rồi gửi")
    if not read_ok:
        return _decision("AMBIGUOUS_COMMIT", "ABORT_ERROR", "không đọc được Sổ giao dịch — không gửi lại mù")
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), dict) else None
    st = F.internal(memory) if memory is not None else {}
    retry_btn = any(RK.infer_field(b) == "pay" and AU.has_any(b.get("name"), RK.RETRY_STEMS) for b in AU.visible_refs(snapshot, role="button"))
    category = "AMBIGUOUS_COMMIT" if retry_btn else ""
    if not category:
        banner = " ".join([str(a) for a in snapshot.get("alerts") or []] + [str(ctx.get("last_banner") or "")]).strip()
        triage = tools.get("triage") if isinstance(tools, Mapping) else None
        if banner and callable(triage):
            try:
                category = str(triage(banner) or "")
            except Exception:  # noqa: BLE001
                category = ""
        category = category or "AMBIGUOUS_COMMIT"
    if category == "FIXABLE_FORM_ERROR":
        return _decision(category, "FIX_FORM_AND_RESUBMIT", "thông báo lỗi biểu mẫu — điền lại toàn bộ rồi gửi")
    if category == "AUTH_HANDOFF_REQUIRED":
        return _decision(category, "REQUIRE_HANDOFF", "kết cục yêu cầu xác thực chủ thẻ")
    if int(st.get("retries_issued") or 0) >= 1:
        return _decision(category, "ABORT_ERROR", "đã gửi lại 1 lần mà Sổ vẫn chưa có biên lai PAID — dừng")
    st["retries_issued"] = int(st.get("retries_issued") or 0) + 1
    return _decision(category, "RETRY_SUBMIT_ONCE", "Sổ chưa có biên lai PAID khớp 5 cột (dòng tiền tố/FAILED không tính) — gửi lại đúng 1 lần")
