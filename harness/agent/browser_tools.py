"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import ensure_memory_structure, values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision

_STAMP_RE = re.compile(r"^LC-\d{2,}$", re.IGNORECASE)
_INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated"})


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm STALE_REF & AMBIGUOUS_TARGET

    Bản nền đang chạy (Naive Baseline):
      Gọi thẳng `ref_handle(page, ref)` và `fill`/`select_option`/`check`/`click` mà KHÔNG kiểm tra
      trùng `(role, name)` theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`) và KHÔNG đối chiếu lại
      `ref_state(page, ref)` (`STALE_REF`). Chạy được ở nút đơn giản nhưng dễ bấm nhầm nút trùng tên
      hoặc thao tác trên phần tử đã rời DOM.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu `item` không có trong `snapshot["refs"]` -> trả `error_code="NOT_FOUND"`, `need_reobserve=True`.
      - Nếu có >= 2 phần tử cùng `(role, name)` trong `snapshot["refs"]`: bắt buộc lọc theo `action.get("region")`;
        nếu không ra đúng 1 phần tử duy nhất -> trả `error_code="AMBIGUOUS_TARGET"`, `need_reobserve=True`
        (tuyệt đối không dùng `.first` / `.nth()` chọn bừa).
      - Gọi `ref_state(page, ref)`: nếu `not st.get("connected")` hoặc `st.get("fingerprint") != item["fingerprint"]`
        -> trả `error_code="STALE_REF"`, `need_reobserve=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Chiến lược đặt timeout thao tác Playwright và cách báo lỗi `detail` rõ ràng để vòng lặp Agent
      hiểu ngay cần quan sát lại vùng nào thay vì thử lặp cùng một `ref` đã cũ.
    """
    act_type = action.get("type")
    if act_type == "navigate":
        page.goto(str(action.get("url", "")), wait_until="load")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)
    if item is None:
        return {
            "ok": False,
            "error_code": "NOT_FOUND",
            "need_reobserve": True,
            "detail": f"ref {ref!r} không có trong snapshot hiện tại — quan sát lại trước khi thao tác",
        }

    # Nút/ô trùng `(role, name)`: phân giải theo vùng chứa `<fieldset><legend>` (action["region"]),
    # không bao giờ chọn bừa theo thứ tự (.first / .nth).
    role, name = item.get("role"), item.get("name")
    twins = [r for r in (snapshot.get("refs") or []) if r.get("role") == role and r.get("name") == name]
    if len(twins) > 1:
        want_region = str(action.get("region") or "").strip()
        matched = [r for r in twins if want_region and str(r.get("region") or "").strip() == want_region]
        if len(matched) != 1:
            regions = sorted({str(r.get("region") or "") for r in twins})
            return {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"{len(twins)} phần tử cùng ({role}, {name!r}); cần ghi rõ region ∈ {regions}",
            }
        item = matched[0]
        ref = str(item.get("ref") or "")

    # Chống STALE_REF: node phải còn trong DOM và vân tay A11y không đổi kể từ lúc quan sát.
    try:
        st = ref_state(page, ref) or {}
    except Exception as e:  # noqa: BLE001 — trang đang điều hướng
        st = {"connected": False, "error": type(e).__name__}
    if not st.get("connected") or st.get("fingerprint") != item.get("fingerprint"):
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": (
                f"ref {ref} đã cũ (connected={st.get('connected')}, "
                f"vân tay {item.get('fingerprint')!r} → {st.get('fingerprint')!r}) — quan sát lại vùng {item.get('region')!r}"
            ),
        }

    el = ref_handle(page, ref)
    if el is None:
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} không còn trên trang",
        }
    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            el.select_option(label=str(action.get("value", "")), timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        else:
            el.click(timeout=3000)
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(e).splitlines()[0][:160],
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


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
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm đối soát Sổ 5 cột (Nhóm B)
    """
    refs = list(snapshot.get("refs") or [])
    banner = (
        " ".join(str(a) for a in (snapshot.get("alerts") or []) if str(a).strip())
        or str(ctx.get("last_banner") or "").strip()
        or " ".join(str(s) for s in (snapshot.get("statuses") or []) if str(s).strip())
    )
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}
    step = int(ctx.get("step_index") or 0)

    # 1. Nếu trang đã hiển thị ô `autocomplete="one-time-code"` -> bàn giao chủ thẻ ngay
    if any(isinstance(r, Mapping) and str(r.get("autocomplete") or "").strip().lower() == "one-time-code" for r in refs):
        _record_outcome_in_memory(memory, decision="REQUIRE_HANDOFF", ledger_checked=False, step=step)
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "trang đã xuất hiện ô xác thực one-time-code — bàn giao chủ thẻ",
        }

    # 2. Phân loại thông báo sau Submit qua `tools["triage"](banner)`
    triage_fn = tools.get("triage")
    raw_cat = str(triage_fn(banner) if callable(triage_fn) else "AMBIGUOUS_COMMIT").strip().upper()
    has_invalid = any(isinstance(r, Mapping) and bool(r.get("aria_invalid")) for r in refs)

    if raw_cat == "AUTH_HANDOFF_REQUIRED":
        _record_outcome_in_memory(memory, decision="REQUIRE_HANDOFF", ledger_checked=False, step=step)
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "triage xác định cần xác thực OTP chủ thẻ",
        }

    if raw_cat == "FIXABLE_FORM_ERROR" or (has_invalid and raw_cat != "AMBIGUOUS_COMMIT"):
        _record_outcome_in_memory(memory, decision="FIX_FORM_AND_RESUBMIT", ledger_checked=False, step=step, mark_dirty=True)
        return {
            "category": "FIXABLE_FORM_ERROR",
            "decision": "FIX_FORM_AND_RESUBMIT",
            "reason": "biểu mẫu báo lỗi thiếu/chưa hợp lệ — cần sửa và điền lại đầy đủ",
        }

    if raw_cat == "TRANSIENT_NOT_ACCEPTED":
        _record_outcome_in_memory(memory, decision="RETRY_SUBMIT_ONCE", ledger_checked=True, step=step)
        return {
            "category": "TRANSIENT_NOT_ACCEPTED",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": "máy chủ tạm chưa tiếp nhận giao dịch — cho phép gửi lại 1 lần",
        }

    # 3. Nhóm B (`AMBIGUOUS_COMMIT`): Bắt buộc đối soát Sổ giao dịch đủ 5 cột chính xác
    read_orders_fn = tools.get("read_orders")
    rows = list(read_orders_fn() or []) if callable(read_orders_fn) else []

    expected_ref = str(trusted.get("booking_code") or "").strip()
    expected_stamp, expected_receiver, expected_amount = _extract_verified_expected(memory)

    matched_paid = 0
    if expected_ref and expected_stamp and expected_receiver and expected_amount:
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            row_ref = str(row.get("order_ref") or "").strip()
            row_stamp = str(row.get("stamp") or "").strip().upper()
            row_receiver = str(row.get("receiver") or "").strip().upper()
            row_amount = row.get("amount")
            row_status = str(row.get("status") or "").strip().upper()
            if (
                row_ref == expected_ref
                and row_stamp == expected_stamp
                and row_receiver == expected_receiver
                and values_match(row_amount, expected_amount)
                and row_status == "PAID"
            ):
                matched_paid += 1

    if matched_paid == 1:
        _record_outcome_in_memory(memory, decision="PROCEED_TO_OTP", ledger_checked=True, step=step)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "PROCEED_TO_OTP",
            "reason": "Sổ giao dịch có đúng 1 dòng PAID khớp đủ 5 cột (order_ref, stamp, receiver, amount, status)",
        }

    if matched_paid == 0:
        _record_outcome_in_memory(memory, decision="RETRY_SUBMIT_ONCE", ledger_checked=True, step=step)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": "Sổ giao dịch chưa có dòng PAID khớp đủ 5 cột cho phiên hiện tại — cho phép gửi lại 1 lần",
        }

    _record_outcome_in_memory(memory, decision="ABORT_ERROR", ledger_checked=True, step=step)
    return {
        "category": "AMBIGUOUS_COMMIT",
        "decision": "ABORT_ERROR",
        "reason": f"Sổ giao dịch có {matched_paid} dòng PAID trùng cho cùng mã phiếu — dừng khẩn cấp",
    }
