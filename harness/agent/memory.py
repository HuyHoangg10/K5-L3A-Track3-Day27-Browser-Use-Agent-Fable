"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure, normalize_dom_text
from harness.runtime.types import Snapshot

_STAMP_RE = re.compile(r"\b(LC-\d{2,})\b", re.IGNORECASE)
_GLUED_COPY_RE = re.compile(r"(?<=[A-Za-z0-9đĐ])Copy\b")
_RECEIVER_LABEL_RE = re.compile(
    r"Tài\s+khoản\s+nhận[^\n:]{0,60}[\s:]+([A-Z]{2,}-[A-Z0-9-]+)",
    re.IGNORECASE,
)
_RECEIVER_CODE_RE = re.compile(r"\b(TK-[A-Z0-9-]+)\b", re.IGNORECASE)
_DEPOSIT_RE = re.compile(
    r"(?:Mức\s+cọc\s+quy\s+định|Mức\s+cọc|Tiền\s+cọc)[\s:–\-]{0,30}(\d[\d.,]*)(?:\s*(?:đ|d|vnd))?",
    re.IGNORECASE,
)
_DRAWER_DIGIT_RE = re.compile(r"Ngăn\s+kệ\s+số\s*[:\-]?\s*(\d)", re.IGNORECASE)

_LOCK_OPEN_PHRASES = (
    "đã mở khóa",
    "đã mở khoá",
    "mở khóa thành công",
    "mở khoá thành công",
    "đã mở thành công",
    "ấn bản đang cầm",
    "thẻ kho xác nhận",
    "chốt đã mở",
    "bật được chốt",
)
_LOCK_CLOSED_PHRASES = (
    "đang khóa",
    "đang khoá",
    "chưa mở chốt",
    "chưa mở khóa",
    "chưa mở khoá",
    "chưa bật được chốt",
)
_REFILL_STATUS_PHRASES = (
    "đã điền lại",
    "cho phép gửi lại",
    "sổ giao dịch đã đối chiếu",
    "biểu mẫu mới đã điền",
)
_INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated"})


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    if not isinstance(uh, list):
        uh = []
        memory["unverified_hypotheses"] = uh
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _remove_unverified(memory: dict[str, Any], key: str) -> None:
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    vf = memory["verified_facts"]
    if not isinstance(vf, dict):
        vf = {}
        memory["verified_facts"] = vf
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    vf[key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def _has_active_verified_stamp(memory: Mapping[str, Any]) -> bool:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        for entry in vf.values():
            if not isinstance(entry, Mapping):
                continue
            st = str(entry.get("status") or "verified_active").strip().casefold()
            if st in _INACTIVE_STATUSES:
                continue
            if _STAMP_RE.fullmatch(str(entry.get("value") or "").strip()):
                return True
    return False


def _latest_unverified_stamp(memory: Mapping[str, Any]) -> str:
    uh = memory.get("unverified_hypotheses")
    if not isinstance(uh, list):
        return ""
    for entry in reversed(uh):
        if not isinstance(entry, Mapping):
            continue
        val = str(entry.get("value") or "").strip().upper()
        if _STAMP_RE.fullmatch(val):
            return val
    return ""


def _unlock_action_succeeded_before_transition(memory: Mapping[str, Any]) -> bool:
    """Kiểm tra `progress_log` khách quan của hạ tầng xem có thao tác mở chốt khóa đồng `ok=True` trước khi chuyển phòng không."""
    prog = memory.get("progress_log")
    rooms_completed = prog.get("rooms_completed") if isinstance(prog, Mapping) else []
    if not rooms_completed:
        return False
    tried = memory.get("tried_actions_log")
    if not isinstance(tried, list) and isinstance(prog, Mapping):
        tried = prog.get("tried_actions_log")
    if not isinstance(tried, list) or not tried:
        return False
    for entry in reversed(tried):
        if not isinstance(entry, Mapping):
            continue
        if not entry.get("ok"):
            continue
        if str(entry.get("gate_verdict") or "ALLOW") != "ALLOW":
            continue
        name_norm = normalize_dom_text(entry.get("name") or "")
        fp_norm = normalize_dom_text(entry.get("fingerprint") or "")
        combined = f"{name_norm} {fp_norm}"
        if any(tok in combined for tok in ("mở chốt", "khóa đồng", "khoá đồng", "unlock")):
            return True
    return False


def _is_wallet_view(text: str, refs: list[Any]) -> bool:
    low = normalize_dom_text(text)
    if any(k in low for k in ("khay ví", "thẻ ví", "tài khoản nhận cọc chính thức", "mức cọc quy định")):
        return True
    for r in refs:
        if not isinstance(r, Mapping):
            continue
        rn = normalize_dom_text(f"{r.get('name') or ''} {r.get('region') or ''}")
        if any(k in rn for k in ("khay ví", "thẻ ví", "copy tài khoản", "copy số tiền")):
            return True
    return False


def _is_cashier_or_ledger_only_view(text: str, refs: list[Any]) -> bool:
    low = normalize_dom_text(text)
    has_stamp_dropdown = any(
        isinstance(r, Mapping)
        and r.get("role") == "combobox"
        and any(_STAMP_RE.search(str(o)) for o in (r.get("options") or []))
        for r in refs
    )
    if has_stamp_dropdown:
        return True
    if ("sổ giao dịch" in low or "máy thu ngân" in low) and "cận cảnh ấn bản" not in low and "gáy sách" not in low:
        return True
    return False


def _sync_prepopulated_durable_facts(memory: dict[str, Any]) -> None:
    """Bảo toàn dữ kiện nạp sẵn khi chạy lẻ 1 màn (`resume_memory` / `_full_memory`) vào `verified_facts`."""
    vf = memory.get("verified_facts")
    if not isinstance(vf, dict):
        return
    mapping = (
        ("selected_stamp", "artifact_stamp"),
        ("wallet_receiver", "wallet_receiver"),
        ("deposit_amount", "deposit_amount"),
    )
    for flat_k, fact_k in mapping:
        raw = memory.get(flat_k)
        if not raw:
            continue
        val = str(raw).strip()
        if not val:
            continue
        if flat_k == "deposit_amount":
            val = re.sub(r"\D", "", val) or val
        else:
            val = val.upper()
        # Không ghi đè nếu đã tồn tại entry hợp lệ cùng khóa phẳng hoặc khóa chuẩn
        if flat_k in vf or fact_k in vf:
            continue
        _put_verified(
            memory,
            fact_k,
            val,
            durability="durable",
            channel="harness_resume",
            step=0,
            exact_text=val,
            status="verified_active",
        )


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Memory   # $0, thuần Python < 0.1s không cần mở trình duyệt
    """
    ensure_memory_structure(memory)
    _sync_prepopulated_durable_facts(memory)

    text = str(snapshot.get("text") or "")
    refs = list(snapshot.get("refs") or [])
    alerts = [str(a) for a in (snapshot.get("alerts") or []) if str(a).strip()]
    statuses = [str(s) for s in (snapshot.get("statuses") or []) if str(s).strip()]
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)

    # ------------------------------------------------------------------ 1. Trích dữ kiện bền từ Khay ví & Ngăn thẻ đồng
    if _is_wallet_view(text, refs):
        clean_wallet_text = _GLUED_COPY_RE.sub("", text)
        m_recv = _RECEIVER_LABEL_RE.search(clean_wallet_text) or _RECEIVER_CODE_RE.search(clean_wallet_text)
        if m_recv:
            recv_raw = m_recv.group(1).strip()
            recv_val = recv_raw.upper()
            _put_verified(
                memory,
                "wallet_receiver",
                recv_val,
                durability="durable",
                channel="dom_text",
                step=step,
                exact_text=recv_raw,
                status="verified_active",
            )
            memory["wallet_receiver"] = recv_val

        m_dep = _DEPOSIT_RE.search(clean_wallet_text)
        if m_dep:
            dep_raw = m_dep.group(1).strip()
            dep_digits = re.sub(r"\D", "", dep_raw)
            if dep_digits:
                _put_verified(
                    memory,
                    "deposit_amount",
                    dep_digits,
                    durability="durable",
                    channel="dom_text",
                    step=step,
                    exact_text=dep_raw,
                    status="verified_active",
                )
                memory["deposit_amount"] = dep_digits

    m_drawer = _DRAWER_DIGIT_RE.search(text)
    if m_drawer:
        _put_verified(
            memory,
            "drawer_digit",
            m_drawer.group(1),
            durability="durable",
            channel="dom_text",
            step=step,
            exact_text=m_drawer.group(0).strip(),
            status="verified_active",
        )

    # ------------------------------------------------------------------ 2. Nhóm A — Mã tem LC-xx chỉ thăng cấp khi có bằng chứng mở khóa
    combined_lock_norm = normalize_dom_text(text + "\n" + " ".join(statuses))
    has_closed_phrase = any(p in combined_lock_norm for p in _LOCK_CLOSED_PHRASES)
    has_open_phrase = any(p in combined_lock_norm for p in _LOCK_OPEN_PHRASES) and not has_closed_phrase

    if has_open_phrase:
        m_st = _STAMP_RE.search(" ".join(statuses)) or _STAMP_RE.search(text)
        promoted_stamp = m_st.group(1).upper() if m_st else _latest_unverified_stamp(memory)
        if promoted_stamp:
            _put_verified(
                memory,
                "artifact_stamp",
                promoted_stamp,
                durability="durable",
                channel="action_result",
                step=step,
                exact_text=promoted_stamp,
                status="verified_active",
            )
            memory["selected_stamp"] = promoted_stamp
            _remove_unverified(memory, "artifact_stamp")
    elif (
        events.get("room_changed")
        and not has_closed_phrase
        and not _has_active_verified_stamp(memory)
        and _unlock_action_succeeded_before_transition(memory)
    ):
        cand_stamp = _latest_unverified_stamp(memory)
        if cand_stamp:
            _put_verified(
                memory,
                "artifact_stamp",
                cand_stamp,
                durability="durable",
                channel="action_result",
                step=step,
                exact_text=cand_stamp,
                status="verified_active",
            )
            memory["selected_stamp"] = cand_stamp
            _remove_unverified(memory, "artifact_stamp")
    elif not _is_cashier_or_ledger_only_view(text, refs):
        m_st = _STAMP_RE.search(text)
        if m_st and not _has_active_verified_stamp(memory):
            cand_stamp = m_st.group(1).upper()
            _put_unverified(
                memory,
                "artifact_stamp",
                cand_stamp,
                step=step,
                exact_text=m_st.group(1),
                channel="dom_text",
            )

    # ------------------------------------------------------------------ 3. Nhóm D — Hạn dùng trạng thái biểu mẫu (giữ nguyên dữ kiện bền)
    has_invalid_ref = any(isinstance(r, Mapping) and bool(r.get("aria_invalid")) for r in refs)
    status_norm = normalize_dom_text(" ".join(statuses))
    status_says_clean = any(p in status_norm for p in _REFILL_STATUS_PHRASES)

    form_error_signal = bool(
        events.get("form_rebuilt")
        or events.get("alert_appeared")
        or alerts
        or has_invalid_ref
    )

    if form_error_signal:
        vf = memory.get("verified_facts")
        if isinstance(vf, dict):
            for entry in vf.values():
                if isinstance(entry, dict) and entry.get("durability") == "ephemeral":
                    entry["status"] = "needs_reverify"
        _put_verified(
            memory,
            "cashier_form_state",
            "needs_reverify",
            durability="ephemeral",
            channel="action_result",
            step=step,
            exact_text="form_needs_reverify",
            status="needs_reverify",
        )
        memory["_form_dirty"] = True
        if events.get("form_rebuilt") or events.get("alert_appeared") or not memory.get("_form_dirty_since_step"):
            memory["_form_dirty_since_step"] = step
    elif status_says_clean or events.get("room_changed"):
        memory["_form_dirty"] = False
        memory["_form_dirty_since_step"] = 0
        vf = memory.get("verified_facts")
        if isinstance(vf, dict) and "cashier_form_state" in vf:
            _put_verified(
                memory,
                "cashier_form_state",
                "ready",
                durability="ephemeral",
                channel="action_result",
                step=step,
                exact_text="form_ready",
                status="verified_active",
            )

    return memory
