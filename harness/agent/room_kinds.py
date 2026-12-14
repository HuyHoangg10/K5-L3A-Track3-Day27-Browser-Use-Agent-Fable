"""Nhận diện LOẠI PHÒNG theo cấu trúc (helper dùng chung) — Owner: Role C (router/agent_loop), Role A dùng cho pipeline.

Thứ tự phòng đổi theo đề nên KHÔNG dùng screen_index. Ưu tiên tín hiệu cấu trúc khi một cận cảnh đang mở:
  - ô mật khẩu (input_type=password)                          -> lobby
  - nhóm >= 3 ảnh cùng vùng tên chỉ khác số thứ tự / bánh số  -> shelf
  - ô one-time-code, form có ô tiền + combobox mã dạng tem     -> cashier
  - combobox cấu hình + fieldset có nút trùng tên              -> chamber
Khi chưa mở gì: chấm điểm từ vựng khái niệm trên tên đồ vật (đã bỏ dấu); không chắc thì "unknown".
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Mapping

from harness.agent import aria_utils as AU

KIND_LOBBY = "lobby"
KIND_SHELF = "shelf"
KIND_CHAMBER = "chamber"
KIND_CASHIER = "cashier"
KIND_UNKNOWN = "unknown"

# Tên khối "## [CONTEXT: ...]" trong harness/SKILL.md (tên tự đặt của nhóm).
CONTEXT_BY_KIND = {
    KIND_LOBBY: "lobby_form",
    KIND_SHELF: "image_shelf_lock",
    KIND_CHAMBER: "rule_chamber",
    KIND_CASHIER: "cashier_ledger",
}

PROP_STEMS = {
    KIND_LOBBY: ("kiem the", "the thanh vien", "dang nhap", "bang thong bao", "kiosk", "check in", "le tan", "tram kiem"),
    KIND_SHELF: ("den", "day den", "ngan the", "to dan", "loi dan", "hop khoa", "o khoa", "gia sach", "ke sach", "muc luc", "ngan keo"),
    KIND_CHAMBER: ("quy che", "noi quy", "ho so", "khi ap", "tu kinh", "dieu khien", "buong"),
    KIND_CASHIER: ("khay vi", "vi thanh vien", "thu ngan", "so giao dich", "dat coc", "thanh toan", "so cai"),
}

WHEEL_UP_STEMS = ("tang", "len", "increase", "up")
WHEEL_DOWN_STEMS = ("giam", "xuong", "decrease", "down")
UNLOCK_STEMS = ("mo chot", "mo khoa", "unlock", "bat chot")
AMOUNT_STEMS = ("so tien", "tien coc", "muc coc", "amount")
RECEIVER_STEMS = ("tai khoan nhan", "nguoi nhan", "receiver", "tai khoan thu huong")
STAMP_FIELD_STEMS = ("tem", "ma tem", "stamp")
PAY_STEMS = ("thanh toan", "dat coc", "pay", "nop coc", "chuyen coc")


def _trailing_number(name: str) -> int | None:
    m = re.search(r"(\d+)\s*$", str(name or ""))
    return int(m.group(1)) if m else None


def shelf_images(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Ảnh trên giá: >= 3 ảnh cùng vùng, tên chỉ khác số thứ tự ở cuối (sắp theo số)."""
    imgs = [r for r in AU.visible_refs(snapshot, role="img") if _trailing_number(r.get("name")) is not None]
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in imgs:
        stem = re.sub(r"\d+\s*$", "", str(r.get("name") or "")).strip()
        groups.setdefault((str(r.get("region") or ""), stem), []).append(r)
    best = max(groups.values(), key=len, default=[])
    if len(best) < 3:
        return []
    return sorted(best, key=lambda r: _trailing_number(r.get("name")) or 0)


def shelf_slot_buttons(snapshot: Mapping[str, Any]) -> dict[int, dict[str, Any]]:
    """Nút chọn từng vị trí trên giá: button có số cuối tên, cùng vùng với ảnh giá."""
    imgs = shelf_images(snapshot)
    if not imgs:
        return {}
    regions = {str(r.get("region") or "") for r in imgs}
    out: dict[int, dict[str, Any]] = {}
    for b in AU.visible_refs(snapshot, role="button"):
        if str(b.get("region") or "") not in regions or AU.is_close_button(b):
            continue
        k = _trailing_number(b.get("name"))
        if k is not None and k not in out:
            out[k] = b
    return out


def wheel_buttons(snapshot: Mapping[str, Any]) -> dict[int, dict[str, dict[str, Any]]]:
    """Bánh số của ổ khoá: {chỉ_số: {"up": ref, "down": ref}} (nhận theo số + từ tăng/giảm)."""
    out: dict[int, dict[str, dict[str, Any]]] = {}
    for b in AU.visible_refs(snapshot, role="button"):
        name = str(b.get("name") or "")
        m = re.search(r"(\d+)\s*[:\-–]\s*(.+)$", name)
        if not m:
            continue
        idx, verb = int(m.group(1)), m.group(2)
        if AU.has_any(verb, WHEEL_UP_STEMS):
            out.setdefault(idx, {})["up"] = b
        elif AU.has_any(verb, WHEEL_DOWN_STEMS):
            out.setdefault(idx, {})["down"] = b
    return out if len(out) >= 3 else {}


def unlock_button(snapshot: Mapping[str, Any]) -> dict[str, Any] | None:
    return next(
        (b for b in AU.visible_refs(snapshot, role="button")
         if b.get("region") != AU.ROOM_REGION and AU.has_any(b.get("name"), UNLOCK_STEMS) and not AU.is_close_button(b)),
        None,
    )


def pay_buttons(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Nút gửi lệnh tiền: button (hiển thị) ngoài vùng phòng, tên mang khái niệm thanh toán/đặt cọc, cùng vùng với ô nhập."""
    out = []
    for b in AU.visible_refs(snapshot, role="button"):
        if b.get("region") == AU.ROOM_REGION or AU.is_close_button(b):
            continue
        if AU.has_any(b.get("name"), PAY_STEMS) and AU.form_controls(snapshot, region=b.get("region")):
            out.append(b)
    return out


def has_password(snapshot: Mapping[str, Any]) -> bool:
    return any(r.get("input_type") == "password" for r in AU.visible_refs(snapshot, role="textbox")) or any(
        r.get("input_type") == "password" for r in AU.visible_refs(snapshot)
    )


def duplicate_named_buttons(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    btns = [b for b in AU.visible_refs(snapshot, role="button") if b.get("region") != AU.ROOM_REGION]
    counts = Counter(str(b.get("name")) for b in btns)
    return [b for b in btns if counts[str(b.get("name"))] >= 2]


def structural_kind(snapshot: Mapping[str, Any]) -> str:
    if has_password(snapshot):
        return KIND_LOBBY
    if AU.otp_fields(snapshot) or pay_buttons(snapshot):
        return KIND_CASHIER
    if shelf_images(snapshot) or wheel_buttons(snapshot):
        return KIND_SHELF
    for cb in AU.visible_refs(snapshot, role="combobox"):
        opts = [o for o in (cb.get("options") or []) if o]
        if any(AU.STAMP_RE.search(str(o)) for o in opts):
            return KIND_CASHIER
    if duplicate_named_buttons(snapshot) and AU.visible_refs(snapshot, role="combobox"):
        return KIND_CHAMBER
    return KIND_UNKNOWN


def vocabulary_kind(snapshot: Mapping[str, Any]) -> str:
    props = AU.room_props(snapshot)
    scores = {k: sum(1 for p in props if AU.has_any(p.get("name"), stems)) for k, stems in PROP_STEMS.items()}
    best = max(scores.values(), default=0)
    if best <= 0:
        return KIND_UNKNOWN
    winners = [k for k, v in scores.items() if v == best]
    return winners[0] if len(winners) == 1 else KIND_UNKNOWN


def classify(snapshot: Mapping[str, Any], memory: Mapping[str, Any] | None = None) -> str:
    """Loại phòng hiện tại: cấu trúc > nhớ theo chữ ký phòng (memory['fable']) > từ vựng tên đồ vật."""
    kind = structural_kind(snapshot)
    if kind != KIND_UNKNOWN:
        return kind
    st = (memory or {}).get("fable") if isinstance(memory, Mapping) else None
    if isinstance(st, Mapping):
        remembered = (st.get("kind_by_sig") or {}).get(AU.room_signature(snapshot))
        if remembered:
            return str(remembered)
    return vocabulary_kind(snapshot)


def context_for(kind: str) -> str | None:
    return CONTEXT_BY_KIND.get(kind)


RETRY_STEMS = ("thu lai", "thanh toan lai", "gui lai", "retry")
PROCEED_STEMS = ("da co bien lai", "nhap otp", "nhap ma", "tiep tuc xac thuc", "sang buoc xac thuc", "proceed")
WALLET_SOURCE_STEMS = ("nguon vi", "nguon tien", "wallet source")
PLEDGE_STEMS = ("cam ket", "pledge")


def infer_field(ref: Mapping[str, Any] | None, action: Mapping[str, Any] | None = None) -> str:
    """Tên trường ngữ nghĩa của phần tử (artifact_stamp | receiver | amount | wallet_source | return_pledge | pay | otp_code | '')."""
    act = action or {}
    given = str(act.get("field") or "").strip()
    if given:
        return given
    if not ref:
        return ""
    role, name = ref.get("role"), ref.get("name")
    if str(ref.get("autocomplete") or "").lower() == AU.OTP_AUTOCOMPLETE:
        return "otp_code"
    if role in ("textbox", "combobox", "spinbutton"):
        if role == "combobox" and any(AU.STAMP_RE.search(str(o)) for o in (ref.get("options") or [])):
            return "artifact_stamp"
        if AU.has_any(name, STAMP_FIELD_STEMS):
            return "artifact_stamp"
        if AU.has_any(name, RECEIVER_STEMS):
            return "receiver"
        if AU.has_any(name, AMOUNT_STEMS):
            return "amount"
        if AU.has_any(name, WALLET_SOURCE_STEMS):
            return "wallet_source"
    if role == "checkbox" and AU.has_any(name, PLEDGE_STEMS):
        return "return_pledge"
    if role == "button" and ref.get("region") != AU.ROOM_REGION and not AU.is_close_button(ref):
        if AU.has_any(name, PAY_STEMS) or AU.has_any(name, RETRY_STEMS):
            return "pay"
    return ""
