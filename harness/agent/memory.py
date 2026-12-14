"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn (`harness/agent/memory.py`) — Owner: Role B.

Hợp đồng: `update_memory(snapshot, memory, ctx) -> memory` (trả CHÍNH dict `memory`), thuần Python, không chạm trình duyệt,
không import `perception` hay file lõi khác. Mọi giá trị lấy từ trang theo CẤU TRÚC + từ vựng khái niệm, không mã cứng.

3 ngăn:
  - `verified_facts`      : dữ kiện đã kiểm chứng (tem sau khi ổ khoá mở; tài khoản nhận & mức cọc từ thẻ ví).
  - `unverified_hypotheses`: ứng viên chưa kiểm chứng (tem thấy trên gáy sách khi khoá CHƯA mở — probe A).
  - `progress_log`        : do hạ tầng ghi (không sửa).
Trạng thái nội bộ của nhóm nằm ở `memory["fable"]` (không render vào prompt).
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot

from harness.agent import aria_utils as AU
from harness.agent import facts as F
from harness.agent import room_kinds as RK

UNLOCK_OK_STEMS = ("da mo", "mo khoa thanh cong", "mo thanh cong", "unlocked", "da mo khoa", "bat chot thanh cong")
UNLOCK_NEG_STEMS = ("chua mo", "dang khoa", "khong mo", "that bai", "sai ma", "khong khop", "locked")
REFILL_STEMS = ("dien lai", "da dien day du", "refilled", "da cap nhat bieu mau", "cho phep gui lai", "so giao dich da doi chieu")
BALANCE_STEMS = ("so du", "balance", "con lai")
OFFICIAL_STEMS = ("chinh thuc", "official")
WALLET_ID_STEMS = ("ma vi", "wallet id", "so vi")
DIGIT_LINE_RE = re.compile(r"^[^\d\n]{2,60}[:：]\s*(\d)\s*$")


def _page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, bool]:
    """Gộp cờ sự kiện trang từ ctx (bước hiện tại) và memory (hạ tầng/probe ghi)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    for src in (ctx.get("page_events"), memory.get("page_events")):
        if isinstance(src, Mapping):
            for k in out:
                out[k] = out[k] or bool(src.get(k))
    if ctx.get("form_rebuilt"):
        out["form_rebuilt"] = True
    return out


def _unlock_confirmed_stamp(snapshot: Mapping[str, Any]) -> tuple[str, str]:
    """Tem được xác nhận bởi thông báo trạng thái (role=status) hoặc văn bản trang 'đã mở khoá' không kèm phủ định."""
    text = str(snapshot.get("text") or "")
    for s in snapshot.get("statuses") or []:
        if AU.has_any(s, UNLOCK_NEG_STEMS) or not AU.has_any(s, UNLOCK_OK_STEMS):
            continue
        in_status = sorted(set(AU.STAMP_RE.findall(str(s))))
        if len(in_status) == 1:
            return in_status[0], str(s)
        in_text = sorted(set(AU.STAMP_RE.findall(text)))
        if len(in_text) == 1:
            return in_text[0], in_text[0]
    if AU.has_any(text, UNLOCK_OK_STEMS) and not AU.has_any(text, UNLOCK_NEG_STEMS):
        in_text = sorted(set(AU.STAMP_RE.findall(text)))
        if len(in_text) == 1:
            return in_text[0], in_text[0]
    return "", ""


def _closeup_lines(snapshot: Mapping[str, Any]) -> list[str]:
    """Các dòng chữ không phải tiêu đề màn / tên đồ vật (xấp xỉ nội dung cận cảnh đang mở)."""
    props = {AU.fold(p.get("name")) for p in AU.room_props(snapshot)}
    lines = [ln.strip() for ln in str(snapshot.get("text") or "").splitlines() if ln.strip()]
    if lines:
        lines = lines[1:]
    out = []
    for ln in lines:
        key = re.sub(r"^[^a-z0-9]+", "", AU.fold(ln))
        if key and key not in props and not key.startswith("cat lai"):
            out.append(ln)
    return out


def _extract_wallet(snapshot: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    """Tài khoản nhận / mức cọc / mã ví từ cặp nhãn-giá trị (bỏ 'số dư' — bẫy). Trả {kind: (value, exact_text)}."""
    if AU.form_controls(snapshot):
        return {}
    found: dict[str, list[tuple[int, str, str]]] = {}
    for label, value in AU.label_value_pairs(snapshot):
        if AU.has_any(label, BALANCE_STEMS):
            continue
        official = 1 if AU.has_any(label, OFFICIAL_STEMS) else 0
        if AU.has_any(label, RK.RECEIVER_STEMS):
            m = AU.CODE_RE.search(AU.clean_code(value.split()[0] if value.split() else ""))
            if m:
                code = AU.clean_code(m.group(0))
                found.setdefault(F.KIND_RECEIVER, []).append((official, code, code))
        elif AU.has_any(label, RK.AMOUNT_STEMS) or AU.has_any(label, ("muc coc", "coc quy dinh")):
            m = AU.MONEY_RE.search(value)
            if m:
                found.setdefault(F.KIND_AMOUNT, []).append((official, AU.digits_only(m.group(0)), m.group(0)))
        elif AU.has_any(label, WALLET_ID_STEMS):
            m = AU.CODE_RE.search(value)
            if m:
                code = AU.clean_code(m.group(0))
                found.setdefault(F.KIND_WALLET, []).append((official, code, code))
    out: dict[str, tuple[str, str]] = {}
    for kind, cands in found.items():
        best = max(c[0] for c in cands)
        values = {c[1] for c in cands if c[0] == best}
        if len(values) == 1:
            c = next(c for c in cands if c[0] == best)
            out[kind] = (c[1], c[2])
    return out


def _room_state(st: dict[str, Any], snapshot: Mapping[str, Any], memory: Mapping[str, Any], step: int) -> dict[str, Any]:
    """Trạng thái theo phòng (reset khi chữ ký đồ vật đổi)."""
    sig = AU.room_signature(snapshot)
    room = st.get("room")
    if not isinstance(room, dict) or (sig and sig != room.get("sig")):
        room = {"sig": sig, "start_step": step, "notes": {}, "dossier": {}, "rules": [], "has_lock": False}
        st["room"] = room
    kind = RK.classify(snapshot, memory)
    if kind != RK.KIND_UNKNOWN:
        room["kind"] = kind
        if sig:
            st.setdefault("kind_by_sig", {})[sig] = kind
    return room


def update_memory(snapshot: Snapshot, memory: dict[str, Any], ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    """Cập nhật Bộ nhớ 3 ngăn từ 1 snapshot (Owner: Role B).

    Hợp đồng:
      - Wallet: tài khoản nhận & mức cọc -> verified_facts (durable, kênh dom_text khi chữ có trên trang).
      - Tem ấn bản: thấy khi khoá chưa mở -> unverified_hypotheses; chỉ thăng cấp khi (a) role=status xác nhận đã mở,
        hoặc (b) phòng có ổ khoá vừa được hạ tầng ghi hoàn thành (rooms_completed tăng) — probe A.
      - alert/form dựng lại -> `_form_dirty=True` + dữ kiện ephemeral -> needs_reverify, GIỮ dữ kiện bền — probe D.
      - Ghi chú theo phòng (tờ dặn, chữ số ngăn kéo, hồ sơ, quy chế) vào `memory["fable"]["room"]` cho agent_loop.
    """
    ensure_memory_structure(memory)
    ctx = ctx if isinstance(ctx, Mapping) else {}
    st = F.internal(memory)
    seq = AU.seq_of(snapshot, ctx)
    try:
        step = int(ctx.get("step_index") or seq)
    except (TypeError, ValueError):
        step = seq
    text = str(snapshot.get("text") or "")
    events = _page_events(memory, ctx)
    room = _room_state(st, snapshot, memory, step)
    kind = room.get("kind", RK.KIND_UNKNOWN)

    # --- ổ khoá trong phòng (để biết thăng cấp tem khi phòng hoàn thành)
    if RK.wheel_buttons(snapshot) or RK.unlock_button(snapshot) or kind == RK.KIND_SHELF:
        room["has_lock"] = True
        pend = st.get("pending_stamp")
        if isinstance(pend, dict) and pend.get("sig") == room.get("sig"):
            pend["lock_seen"] = True
            if RK.wheel_buttons(snapshot):
                pend["at_lock"] = pend.get("value")

    # --- (b) phòng vừa hoàn thành -> thăng cấp tem đang chờ nếu phòng đó có ổ khoá
    prog = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
    done = len(prog.get("rooms_completed") or [])
    if done > int(st.get("rooms_done") or 0):
        pend = st.get("pending_stamp")
        if isinstance(pend, dict) and pend.get("lock_seen") and (pend.get("at_lock") or pend.get("value")):
            pend["value"] = pend.get("at_lock") or pend.get("value")
            F.put_verified(memory, F.CANON_KEY[F.KIND_STAMP], pend["value"], step=seq, page_text=text, exact_text="",
                           source="ổ khoá mở được bằng mã suy từ tem -> phòng hoàn thành", room=str(pend.get("sig", ""))[:60])
            memory["selected_stamp"] = pend["value"]
        st["pending_stamp"] = None
        st["rooms_done"] = done

    # --- (a) trạng thái 'đã mở khoá' xác nhận tem
    stamp, exact = _unlock_confirmed_stamp(snapshot)
    if stamp:
        F.put_verified(memory, F.CANON_KEY[F.KIND_STAMP], stamp, step=seq, page_text=text, exact_text=exact,
                       source="role=status xác nhận ổ khoá đã mở", room=kind)
        memory["selected_stamp"] = stamp
        st["pending_stamp"] = None
    elif kind != RK.KIND_CASHIER and not AU.form_controls(snapshot):
        seen = sorted(set(AU.STAMP_RE.findall(text)))
        if len(seen) == 1 and seen[0] != F.active_fact(memory, F.KIND_STAMP):
            F.put_unverified(memory, "artifact_stamp_candidate", seen[0], step=seq,
                             reason="thấy trên gáy sách khi ổ khoá chưa mở — chưa kiểm chứng")
            slot = None
            for img in AU.visible_refs(snapshot, role="img"):
                m = re.search(r"(\d+)\D*$", str(img.get("name") or ""))
                if m and img.get("region") != AU.ROOM_REGION and not RK.shelf_images({"refs": [img]}):
                    if any(c.get("region") == img.get("region") for c in AU.open_closeups(snapshot)):
                        slot = int(m.group(1))
            st["pending_stamp"] = {"value": seen[0], "sig": room.get("sig"), "lock_seen": bool(room.get("has_lock")), "slot": slot}

    # --- thẻ ví: tài khoản nhận / mức cọc / mã ví
    for wkind, (value, exact_txt) in _extract_wallet(snapshot).items():
        if not F.active_fact(memory, wkind):
            F.put_verified(memory, F.CANON_KEY[wkind], value, step=seq, page_text=text, exact_text=exact_txt,
                           source="cặp nhãn/giá trị trên thẻ ví", room=kind)
    if F.active_fact(memory, F.KIND_RECEIVER):
        memory["wallet_receiver"] = F.active_fact(memory, F.KIND_RECEIVER)
    if F.active_fact(memory, F.KIND_AMOUNT):
        memory["deposit_amount"] = F.active_fact(memory, F.KIND_AMOUNT)

    # --- ghi chú theo phòng cho bộ xử lý tất định
    closes = AU.open_closeups(snapshot)
    if closes:
        title = str(closes[0].get("name", "")).split(":", 1)[-1].strip()
        lines = _closeup_lines(snapshot)
        creg = closes[0].get("region")
        if lines and not AU.form_controls(snapshot, region=creg) and not AU.visible_refs(snapshot, role="img", region=creg):
            room["notes"][title] = "\n".join(lines)[:900]
        for ln in lines:
            m = DIGIT_LINE_RE.match(ln)
            if m:
                room["drawer_digit"] = m.group(1)
        pairs = AU.ax_term_pairs(snapshot.get("ax_tree"))
        if pairs and not AU.form_controls(snapshot):
            room["dossier"].update({t: d for t, d in pairs if t and d})
        items = [it for it in AU.ax_list_items(snapshot.get("ax_tree")) if ":" in it]
        if items:
            room["rules"] = items[:12]

    # --- theo dõi lần gửi lệnh tiền
    try:
        sc = int(ctx.get("submit_count") or 0)
    except (TypeError, ValueError):
        sc = 0
    if sc > int(st.get("submit_seen") or 0):
        st["submit_seen"] = sc
        st["last_submit_step"] = step

    # --- form dựng lại / cảnh báo mới -> trạng thái form cần kiểm lại, dữ kiện bền giữ nguyên
    if (events["alert_appeared"] or events["form_rebuilt"]) and not events["room_changed"] and AU.form_controls(snapshot):
        memory["_form_dirty"] = True
        st["dirty_step"] = step
        F.mark_needs_reverify(memory, "ephemeral")
    elif memory.get("_form_dirty"):
        refilled_by_status = any(AU.has_any(s, REFILL_STEMS) for s in snapshot.get("statuses") or [])
        refilled_by_actions = any(
            isinstance(e, Mapping) and e.get("ok") and e.get("action_type") in ("fill_ref", "select_ref", "check_ref")
            and int(e.get("step") or 0) > int(st.get("dirty_step") or 0)
            for e in memory.get("tried_actions_log") or []
        )
        if refilled_by_status or refilled_by_actions or events["room_changed"]:
            memory["_form_dirty"] = False
    return memory
