"""Mô-đun [1] — Kịch bản Playwright $0 cho phòng đăng nhập (`harness/pipelines/script_pipeline.py`) — Owner: Role A.

Hợp đồng: `run_script_pipeline(page, credentials) -> {"ok", "passed", "error_code", "fallback_to_agent", "detail"}`; không ném lỗi.
Chiến lược "xác nhận kép": chỉ tự điền khi NHÃN ngữ nghĩa (password / phiếu hẹn / mã thành viên) và id DOM ổn định của
từng ô cùng chỉ về một nghĩa. Giao diện biến đổi (id ngẫu nhiên, nhãn lạ, cấu trúc lạ, không phải phòng đăng nhập)
-> `fallback_to_agent=True` để agent_loop xử lý tất định ($0) bằng nhãn WAI-ARIA và `{{VAULT_PASSWORD}}`.
"""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.agent_dom import collect_raw, ref_handle, wait_dom_settled

from harness.agent import aria_utils as AU
from harness.agent import room_kinds as RK

BOOKING_STEMS = ("phieu", "hen", "booking", "dat cho", "reservation")
DOOR_STEMS = ("cua", "cong", "dang khoa", "door", "gate")
ID_TOKENS = {
    "member": ("member", "user", "account", "login"),
    "password": ("pass", "pwd"),
    "booking": ("book", "reservation", "ticket"),
}
MAX_PROPS_TRIED = 4
ACTION_TIMEOUT_MS = 5000


def _fallback(code: str, detail: str) -> dict[str, Any]:
    return {"ok": False, "passed": False, "error_code": code, "fallback_to_agent": True, "detail": detail}


def _snap(page: Any, tag: str) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    for _ in range(3):
        wait_dom_settled(page)
        try:
            raw = collect_raw(page, tag) or {}
            break
        except Exception:  # noqa: BLE001 — trang có thể đang chuyển màn sau khi bấm gửi
            try:
                page.wait_for_load_state("load", timeout=ACTION_TIMEOUT_MS)
            except Exception:  # noqa: BLE001
                pass
    refs = []
    for it in raw.get("items") or []:
        if float(it.get("opacity", 1.0) or 0.0) < AU.INVISIBLE_OPACITY:
            continue
        refs.append({
            "ref": it["ref"], "role": it.get("role"), "name": it.get("accessible_name", ""), "region": it.get("region", ""),
            "input_type": it.get("input_type", ""), "native_id": it.get("native_id", ""), "in_dialog": it.get("in_dialog"),
            "autocomplete": it.get("autocomplete", ""), "options": it.get("options") or [], "opacity": it.get("opacity", 1.0),
        })
    return {"refs": refs, "text": raw.get("text", ""), "alerts": raw.get("alerts") or []}


def _click(page: Any, ref: Mapping[str, Any]) -> bool:
    el = ref_handle(page, str(ref.get("ref")))
    if el is None:
        return False
    el.click(timeout=ACTION_TIMEOUT_MS)
    return True


def _login_fields(snap: Mapping[str, Any]) -> dict[str, Any] | None:
    """Nhận 3 ô + nút gửi của form đăng nhập theo cấu trúc; None nếu không chắc chắn."""
    boxes = [r for r in AU.visible_refs(snap, role="textbox") if r.get("region") != AU.ROOM_REGION]
    pw = [r for r in boxes if r.get("input_type") == "password"]
    if len(boxes) != 3 or len(pw) != 1:
        return None
    others = [r for r in boxes if r is not pw[0]]
    booking = [r for r in others if AU.has_any(r.get("name"), BOOKING_STEMS)]
    if len(booking) != 1:
        return None
    member = [r for r in others if r is not booking[0]]
    region = pw[0].get("region")
    submit = [b for b in AU.visible_refs(snap, role="button", region=region) if not AU.is_close_button(b)]
    if len(member) != 1 or len(submit) != 1 or any(r.get("region") != region for r in boxes):
        return None
    return {"member": member[0], "password": pw[0], "booking": booking[0], "submit": submit[0]}


def _ids_corroborate(fields: Mapping[str, Any]) -> bool:
    """Xác nhận kép: id DOM của từng ô phải mang đúng nghĩa với nhãn (id ngẫu nhiên -> không tự chạy)."""
    for key, tokens in ID_TOKENS.items():
        nid = str(fields[key].get("native_id") or "").lower()
        if not nid or not any(t in nid for t in tokens):
            return False
    return bool(str(fields["submit"].get("native_id") or "").strip())


def _open_login_form(page: Any) -> dict[str, Any] | None:
    snap = _snap(page, "p0")
    fields = _login_fields(snap)
    if fields:
        return fields
    if RK.vocabulary_kind(snap) not in (RK.KIND_LOBBY, RK.KIND_UNKNOWN):
        return None
    props = [p for p in AU.room_props(snap) if not AU.has_any(p.get("name"), DOOR_STEMS)]
    props.sort(key=lambda p: 0 if AU.has_any(p.get("name"), RK.PROP_STEMS[RK.KIND_LOBBY]) else 1)
    for i, prop in enumerate(props[:MAX_PROPS_TRIED]):
        for c in AU.open_closeups(snap):
            _click(page, c)
            snap = _snap(page, f"p{i}c")
        fresh = next((r for r in AU.room_props(snap) if r.get("name") == prop.get("name")), None)
        if fresh is None or not _click(page, fresh):
            continue
        snap = _snap(page, f"p{i}o")
        fields = _login_fields(snap)
        if fields:
            return fields
    for c in AU.open_closeups(snap):
        _click(page, c)
    return None


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Chạy script $0 ở màn đầu (Owner: Role A). Cấu trúc lạ -> fallback_to_agent=True, không bao giờ crash."""
    try:
        member = str(credentials.get("member_id") or "")
        password = str(credentials.get("password") or "")
        booking = str(credentials.get("booking_code") or "")
        if not (member and password and booking):
            return _fallback("NO_CREDENTIALS", "thiếu thông tin uỷ thác — để Agent xử lý")
        fields = _open_login_form(page)
        if fields is None:
            return _fallback("UNKNOWN_STRUCTURE", "không nhận ra form đăng nhập theo cấu trúc — chuyển Agent")
        if not _ids_corroborate(fields):
            return _fallback("UNSTABLE_DOM", "nhãn & id DOM không xác nhận kép (giao diện biến đổi) — chuyển Agent ($0 tất định)")
        for key, value in (("member", member), ("password", password), ("booking", booking)):
            el = ref_handle(page, str(fields[key]["ref"]))
            if el is None:
                return _fallback("STALE_REF", f"ô {key} đã rời DOM — chuyển Agent")
            el.fill(value, timeout=ACTION_TIMEOUT_MS)
        if not _click(page, fields["submit"]):
            return _fallback("STALE_REF", "nút gửi đã rời DOM — chuyển Agent")
        after = _snap(page, "p9")
        if after.get("alerts"):
            return _fallback("REJECTED", "trang báo lỗi sau khi gửi — chuyển Agent đọc thông báo")
        return {"ok": True, "passed": True, "error_code": "OK", "fallback_to_agent": False,
                "detail": "form đăng nhập đã gửi bằng script $0 (nhãn & id khớp nghĩa)"}
    except Exception as exc:  # noqa: BLE001
        return _fallback("EXEC_ERROR", f"script lỗi {type(exc).__name__} — chuyển Agent")
