"""Mô-đun [2] — Quan sát DOM & cây WAI-ARIA thuần (`harness/agent/perception.py`) — Owner: Role A.

Hợp đồng: `observe_page(page, seq) -> Snapshot`; KHÔNG nhận/sửa memory, không import mô-đun lõi khác.
  - Chờ DOM ổn định (`wait_dom_settled`) và lặp lại khi `raw["busy"]`/`raw["pending_fetch"]` còn bật (aria-busy).
  - Loại 100% phần tử opacity < 0.05 (nút tàng hình) khỏi `refs`.
  - Mỗi ref có `fingerprint = role|name|region`; `text` <= MAX_SNAPSHOT_CHARS; kèm `ax_tree` thật của Chromium.
"""
from __future__ import annotations

from typing import Any

from harness.runtime.agent_dom import aria_tree, collect_raw, wait_dom_settled
from harness.runtime.types import MAX_SNAPSHOT_CHARS, RefItem, Snapshot

INVISIBLE_OPACITY = 0.05
SETTLE_ROUNDS = 4
MAX_AX_CHARS = 20_000


def _settled_raw(page: Any, snap_id: str) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    for _ in range(SETTLE_ROUNDS):
        wait_dom_settled(page)
        raw = collect_raw(page, snap_id) or {}
        if not raw.get("busy") and not int(raw.get("pending_fetch") or 0):
            break
    return raw


def observe_page(page: Any, seq: int) -> Snapshot:
    """Chụp Snapshot sạch (Owner: Role A). Lọc tàng hình, đính fingerprint, giới hạn kích thước."""
    snap_id = f"s{seq}"
    raw = _settled_raw(page, snap_id)
    refs: list[RefItem] = []
    hidden = 0
    for it in raw.get("items") or []:
        try:
            opacity = float(it.get("opacity", 1.0))
        except (TypeError, ValueError):
            opacity = 1.0
        if opacity < INVISIBLE_OPACITY:
            hidden += 1
            continue
        role = str(it.get("role") or "")
        name = str(it.get("accessible_name") or "")
        region = str(it.get("region") or "")
        refs.append({
            "ref": it["ref"],
            "role": role,
            "name": name,
            "region": region,
            "in_dialog": bool(it.get("in_dialog")),
            "tag": str(it.get("tag") or ""),
            "input_type": str(it.get("input_type") or ""),
            "native_id": str(it.get("native_id") or ""),
            "autocomplete": str(it.get("autocomplete") or ""),
            "aria_invalid": bool(it.get("aria_invalid")),
            "described_by": str(it.get("described_by") or ""),
            "options": list(it.get("options") or []),
            "checked": it.get("checked"),
            "href": str(it.get("href") or ""),
            "src": str(it.get("src") or ""),
            "opacity": opacity,
            "bbox": it.get("bbox") or {"x": 0, "y": 0, "width": 0, "height": 0},
            "fingerprint": str(it.get("fingerprint") or f"{role}|{name}|{region}"),
        })
    try:
        ax = aria_tree(page)
    except Exception as exc:  # noqa: BLE001
        ax = f"(aria_snapshot lỗi: {type(exc).__name__})"
    return {
        "snapshot_id": snap_id,
        "refs": refs,
        "text": str(raw.get("text") or "")[:MAX_SNAPSHOT_CHARS],
        "ax_tree": str(ax or "")[:MAX_AX_CHARS],
        "alerts": [str(a) for a in (raw.get("alerts") or []) if str(a).strip()],
        "statuses": [str(s) for s in (raw.get("statuses") or []) if str(s).strip()],
        "url": str(raw.get("url") or ""),
    }
