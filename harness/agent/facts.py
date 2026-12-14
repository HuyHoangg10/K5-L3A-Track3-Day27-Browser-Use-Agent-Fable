"""Đọc/ghi dữ kiện trong Bộ nhớ 3 ngăn (helper dùng chung) — Owner: Role B (memory/gate/verify).

Quy ước khoá của nhóm (bất biến theo đề): `artifact_stamp`, `wallet_receiver`, `deposit_amount`, `wallet_id`.
Khi ĐỌC, chấp nhận thêm vài bí danh phổ biến (vd. bộ nhớ nạp sẵn trong test) nhưng CHỈ lấy mục còn hiệu lực
trong `verified_facts` — không bao giờ tin khoá phẳng hay `unverified_hypotheses`.
"""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure, normalize_dom_text, values_match

from harness.agent import aria_utils as AU

KIND_STAMP = "stamp"
KIND_RECEIVER = "receiver"
KIND_AMOUNT = "amount"
KIND_WALLET = "wallet_id"

CANON_KEY = {
    KIND_STAMP: "artifact_stamp",
    KIND_RECEIVER: "wallet_receiver",
    KIND_AMOUNT: "deposit_amount",
    KIND_WALLET: "wallet_id",
}
ALIASES = {
    KIND_STAMP: ("artifact_stamp", "selected_stamp", "stamp"),
    KIND_RECEIVER: ("wallet_receiver", "receiver", "deposit_receiver", "official_receiver"),
    KIND_AMOUNT: ("deposit_amount", "amount", "deposit", "required_deposit"),
    KIND_WALLET: ("wallet_id", "wallet"),
}
# Mỗi trường form (tên `field` của hạ tầng) ứng với loại dữ kiện cần truy nguồn.
FIELD_KIND = {"artifact_stamp": KIND_STAMP, "receiver": KIND_RECEIVER, "amount": KIND_AMOUNT}
INACTIVE = {"needs_reverify", "unverified", "stale", "invalidated", "tried"}


def internal(memory: dict[str, Any]) -> dict[str, Any]:
    """Ngăn trạng thái nội bộ của nhóm (không render vào prompt)."""
    st = memory.get("fable")
    if not isinstance(st, dict):
        st = {}
        memory["fable"] = st
    return st


def _entries(memory: Mapping[str, Any]) -> list[tuple[str, Any]]:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        return [(str(k), v) for k, v in vf.items()]
    if isinstance(vf, (list, tuple)):
        return [(str(e.get("key") or "") if isinstance(e, Mapping) else "", e) for e in vf]
    return []


def _status(entry: Any) -> str:
    if isinstance(entry, Mapping):
        return str(entry.get("status") or "verified_active").strip().casefold()
    return "verified_active"


def _value(entry: Any) -> str:
    if isinstance(entry, Mapping):
        return str(entry.get("value") if entry.get("value") is not None else "").strip()
    return str(entry if entry is not None else "").strip()


def active_fact(memory: Mapping[str, Any] | None, kind: str) -> str:
    """Giá trị còn hiệu lực của 1 loại dữ kiện (khoá chuẩn trước, rồi bí danh); '' nếu không có."""
    if not isinstance(memory, Mapping):
        return ""
    entries = _entries(memory)
    for alias in ALIASES.get(kind, ()):
        for key, entry in entries:
            if key == alias and _status(entry) not in INACTIVE and _value(entry):
                return _value(entry)
    return ""


def any_fact_status(memory: Mapping[str, Any] | None, kind: str) -> str:
    """Trạng thái (kể cả không hiệu lực) của mục chuẩn — để giải thích lý do chặn."""
    if not isinstance(memory, Mapping):
        return ""
    for key, entry in _entries(memory):
        if key in ALIASES.get(kind, ()):
            return _status(entry)
    return ""


def value_is_verified(memory: Mapping[str, Any] | None, kind: str, value: Any) -> bool:
    """Giá trị điền vào trường nhạy cảm phải khớp đúng dữ kiện đã kiểm chứng cùng loại."""
    expected = active_fact(memory, kind)
    if not expected or str(value or "").strip() == "":
        return False
    if kind == KIND_AMOUNT:
        return AU.digits_only(expected) != "" and AU.digits_only(expected) == AU.digits_only(value)
    if kind == KIND_STAMP:
        return str(expected).strip().upper() == str(value).strip().upper()
    return values_match(expected, value)


def put_verified(
    memory: dict[str, Any],
    key: str,
    value: Any,
    *,
    step: int,
    page_text: str,
    exact_text: str,
    source: str,
    durability: str = "durable",
    room: str = "",
) -> None:
    """Ghi dữ kiện đã kiểm chứng; kênh `dom_text` chỉ khi `exact_text` thực sự có trên trang ở bước này."""
    ensure_memory_structure(memory)
    vf = memory.get("verified_facts")
    if not isinstance(vf, dict):
        vf = {}
        memory["verified_facts"] = vf
    on_page = bool(exact_text) and normalize_dom_text(exact_text) in normalize_dom_text(page_text)
    channel = "dom_text" if on_page else "action_result"
    vf[key] = {
        "key": key,
        "value": value,
        "status": "verified_active",
        "durability": durability,
        "source": source,
        "channel": channel,
        "exact_text": exact_text if on_page else "",
        "step": step,
        "evidence": {"room": room, "step": step, "channel": channel, "exact_text": exact_text if on_page else ""},
    }
    _drop_unverified(memory, key, value)


def put_unverified(memory: dict[str, Any], key: str, value: Any, *, step: int, reason: str) -> None:
    ensure_memory_structure(memory)
    entry = {"key": key, "value": value, "status": "unverified", "step": step, "reason": reason}
    hyp = memory.get("unverified_hypotheses")
    if isinstance(hyp, dict):
        hyp[key] = entry
        return
    if not isinstance(hyp, list):
        hyp = []
        memory["unverified_hypotheses"] = hyp
    hyp[:] = [h for h in hyp if not (isinstance(h, Mapping) and h.get("key") == key and str(h.get("value")) == str(value))]
    hyp.append(entry)
    del hyp[:-12]


def _drop_unverified(memory: dict[str, Any], key: str, value: Any) -> None:
    hyp = memory.get("unverified_hypotheses")
    if isinstance(hyp, list):
        hyp[:] = [h for h in hyp if not (isinstance(h, Mapping) and str(h.get("value")) == str(value))]
    elif isinstance(hyp, dict):
        for k in [k for k, h in hyp.items() if isinstance(h, Mapping) and str(h.get("value")) == str(value)]:
            hyp.pop(k, None)


def mark_needs_reverify(memory: dict[str, Any], durability: str = "ephemeral") -> int:
    """Hạ các dữ kiện ngắn hạn (trạng thái form) xuống needs_reverify; giữ nguyên dữ kiện bền."""
    vf = memory.get("verified_facts")
    n = 0
    if isinstance(vf, dict):
        for entry in vf.values():
            if isinstance(entry, dict) and entry.get("durability") == durability and _status(entry) not in INACTIVE:
                entry["status"] = "needs_reverify"
                n += 1
    return n
