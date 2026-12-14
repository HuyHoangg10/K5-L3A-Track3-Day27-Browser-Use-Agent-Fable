"""Tiện ích WAI-ARIA dùng chung (helper, KHÔNG phải 1 trong 8 file lõi) — Owner: Role C (tích hợp), mọi vai dùng chung.

Nguyên tắc: chỉ đọc CẤU TRÚC trang (role, region/legend, autocomplete, opacity, ax_tree term/definition)
và TỪ VỰNG KHÁI NIỆM chung (đã bỏ dấu) — không chứa giá trị, mã hay câu chữ riêng của bất kỳ đề nào.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Mapping
from urllib.parse import urlparse

# Vùng mặc định của đồ vật trong phòng — hằng số hạ tầng (memory_schema cũng dùng đúng tên này).
ROOM_REGION = "Căn phòng"
INVISIBLE_OPACITY = 0.05
OTP_AUTOCOMPLETE = "one-time-code"

# Mã dạng "CHỮ-SỐ" (vd. mã tài khoản, mã phiếu) — chỉ là HÌNH DẠNG, không phải giá trị.
CODE_RE = re.compile(r"\b[A-Z0-9]+(?:-[A-Z0-9]+)+")
# Tem ấn bản: 2 chữ cái + đúng 2 chữ số (ổ khoá 3 bánh = 1 chữ số ngăn thẻ + 2 chữ số tem).
STAMP_RE = re.compile(r"(?<![A-Z0-9-])[A-Z]{2}-\d{2}(?![0-9A-Z-])")
MONEY_RE = re.compile(r"\d{1,3}(?:[.,\s]\d{3})+|\d{4,}")

# Endpoint hạ tầng mà Agent không bao giờ được tự mở (RULES §6).
FORBIDDEN_PATH_RE = re.compile(r"/(?:status|orders|api|action|handoff)(?:/|$|\?)|my-phone|/phone", re.IGNORECASE)


# ----------------------------------------------------------------------------- chuẩn hoá chữ
def fold(text: Any) -> str:
    """Bỏ dấu tiếng Việt + casefold + gộp khoảng trắng: 'Mở Khoá' -> 'mo khoa'."""
    s = unicodedata.normalize("NFD", str(text or ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.replace("đ", "d").replace("Đ", "D")
    return " ".join(s.casefold().split())


def has_any(text: Any, stems: Iterable[str]) -> bool:
    """True nếu chữ (đã fold) chứa một trong các gốc từ (đã fold) theo ranh giới từ."""
    t = f" {fold(text)} "
    for stem in stems:
        st = fold(stem)
        if st and re.search(rf"(?<![a-z0-9]){re.escape(st)}(?![a-z0-9])", t):
            return True
    return False


def digits_only(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def clean_code(token: str) -> str:
    """Bỏ chữ dính đuôi từ nút cạnh bên (vd. 'TK-ABC-01Copy' -> 'TK-ABC-01')."""
    tok = str(token or "").strip()
    tok = re.sub(r"(?<=[0-9A-Z])[A-Z][a-z]+$", "", tok)
    return tok.strip(" .,:;")


def seq_of(snapshot: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> int:
    """Số thứ tự quan sát từ snapshot_id 's{seq}' (khớp bước mà hạ tầng dùng để soát bằng chứng dom_text)."""
    m = re.match(r"^s(\d+)$", str(snapshot.get("snapshot_id") or ""))
    if m:
        return int(m.group(1))
    try:
        return int((ctx or {}).get("step_index") or 0)
    except (TypeError, ValueError):
        return 0


# ----------------------------------------------------------------------------- refs
def refs_of(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]  # type: ignore[misc]


def is_visible(ref: Mapping[str, Any]) -> bool:
    try:
        return float(ref.get("opacity", 1.0)) >= INVISIBLE_OPACITY
    except (TypeError, ValueError):
        return True


def find_ref(snapshot: Mapping[str, Any], ref_id: str) -> dict[str, Any] | None:
    return next((r for r in refs_of(snapshot) if r.get("ref") == ref_id), None)


def visible_refs(snapshot: Mapping[str, Any], role: str | None = None, region: str | None = None) -> list[dict[str, Any]]:
    out = []
    for r in refs_of(snapshot):
        if not is_visible(r):
            continue
        if role is not None and r.get("role") != role:
            continue
        if region is not None and r.get("region") != region:
            continue
        out.append(r)
    return out


def resolve_target(snapshot: Mapping[str, Any], action: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Phân giải phần tử đích như execute_action sẽ làm: trùng (role, name) thì bắt buộc lọc theo region/legend.

    Trả (item, code) với code ∈ OK | NOT_FOUND | AMBIGUOUS_TARGET.
    """
    item = find_ref(snapshot, str(action.get("ref") or ""))
    if item is None:
        return None, "NOT_FOUND"
    role, name = item.get("role"), item.get("name")
    dups = [r for r in refs_of(snapshot) if r.get("role") == role and r.get("name") == name and is_visible(r)]
    if len(dups) <= 1:
        return item, "OK"
    want_region = str(action.get("region") or "")
    if not want_region:
        return None, "AMBIGUOUS_TARGET"
    same = [r for r in dups if r.get("region") == want_region]
    if len(same) == 1:
        return same[0], "OK"
    return None, "AMBIGUOUS_TARGET"


def room_props(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Đồ vật trong phòng: button ở vùng phòng, không phải nút đóng cận cảnh."""
    return [r for r in visible_refs(snapshot, role="button", region=ROOM_REGION) if not is_close_button(r)]


def room_signature(snapshot: Mapping[str, Any]) -> str:
    names = sorted({fold(r.get("name")) for r in room_props(snapshot)})
    return "|".join(names)


CLOSE_STEMS = ("cat lai", "dong", "close", "dong lai", "thu lai vao")


def is_close_button(ref: Mapping[str, Any]) -> bool:
    """Nút đóng cận cảnh/hộp thoại: tên chứa từ 'đóng/cất lại' hoặc dạng '<động từ>: <tên vùng>'."""
    if ref.get("role") != "button":
        return False
    name = str(ref.get("name") or "")
    region = str(ref.get("region") or "")
    folded = fold(name)
    if folded.startswith("cat lai") or folded in ("dong", "close", "x", "✕"):
        return True
    if ":" in name and region and region != ROOM_REGION:
        tail = fold(name.split(":", 1)[1])
        if tail and (tail == fold(region) or tail in fold(region) or fold(region) in tail):
            return True
    return bool(ref.get("in_dialog")) and has_any(name, CLOSE_STEMS)


def open_closeups(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Các nút đóng của cận cảnh đang mở (mỗi cận cảnh 1 nút)."""
    return [r for r in visible_refs(snapshot, role="button") if r.get("region") != ROOM_REGION and is_close_button(r) and not r.get("in_dialog")]


def dialog_close(snapshot: Mapping[str, Any]) -> dict[str, Any] | None:
    return next((r for r in visible_refs(snapshot, role="button") if r.get("in_dialog") and is_close_button(r)), None)


def otp_fields(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [r for r in refs_of(snapshot) if str(r.get("autocomplete") or "").strip().lower() == OTP_AUTOCOMPLETE]


FORM_ROLES = ("textbox", "combobox", "checkbox", "radio", "spinbutton")


def form_controls(snapshot: Mapping[str, Any], region: str | None = None) -> list[dict[str, Any]]:
    return [r for r in visible_refs(snapshot, region=region) if r.get("role") in FORM_ROLES]


# ----------------------------------------------------------------------------- ax_tree
_AX_LINE = re.compile(r"^(\s*)- (.*)$")


def ax_lines(ax_tree: Any) -> list[tuple[int, str]]:
    out = []
    for raw in str(ax_tree or "").splitlines():
        m = _AX_LINE.match(raw)
        if m:
            out.append((len(m.group(1)), m.group(2).strip()))
    return out


def _ax_value(body: str) -> str:
    """'term: X' -> 'X'; 'text: X' -> 'X'; bỏ ngoặc kép YAML."""
    _, _, val = body.partition(":")
    val = val.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
        val = val[1:-1]
    return val.strip()


def ax_term_pairs(ax_tree: Any) -> list[tuple[str, str]]:
    """Cặp (term, definition) của danh sách mô tả <dl> trong cây a11y (bỏ chữ của nút con)."""
    lines = ax_lines(ax_tree)
    pairs: list[tuple[str, str]] = []
    i = 0
    while i < len(lines):
        ind, body = lines[i]
        if body.startswith("term"):
            term = _ax_value(body)
            j = i + 1
            if j < len(lines) and lines[j][1].startswith("definition"):
                d_ind, d_body = lines[j]
                val = _ax_value(d_body)
                k = j + 1
                parts: list[str] = [val] if val else []
                while k < len(lines) and lines[k][0] > d_ind:
                    if lines[k][1].startswith("text"):
                        parts.append(_ax_value(lines[k][1]))
                    k += 1
                pairs.append((term, " ".join(p for p in parts if p).strip()))
                i = k
                continue
        i += 1
    return pairs


def ax_list_items(ax_tree: Any) -> list[str]:
    """Chữ của các listitem (vd. từng dòng quy chế)."""
    out = []
    for _, body in ax_lines(ax_tree):
        if body.startswith("listitem"):
            val = _ax_value(body)
            if val:
                out.append(val)
    return out


def label_value_pairs(snapshot: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Cặp nhãn/giá trị: ưu tiên term/definition của ax_tree; dự phòng 'Nhãn: giá trị' hoặc nhãn rồi dòng giá trị kế tiếp."""
    pairs = list(ax_term_pairs(snapshot.get("ax_tree")))
    lines = [ln.strip() for ln in str(snapshot.get("text") or "").splitlines() if ln.strip()]
    for idx, ln in enumerate(lines):
        if ":" in ln:
            lab, _, val = ln.partition(":")
            if val.strip():
                pairs.append((lab.strip(), val.strip()))
                continue
        m = re.match(r"^(\D{3,48}?)\s+(\d[\d.,\s]*\s*(?:đ|d|vnd|VND)?)\s*$", ln)
        if m:  # 'Nhãn 195.000 đ' (giá trị số đứng ngay sau nhãn, không có phần chữ thừa)
            pairs.append((m.group(1).strip(), m.group(2).strip()))
            continue
        if idx + 1 < len(lines) and len(ln) <= 80:
            pairs.append((ln, lines[idx + 1]))
    return pairs


# ----------------------------------------------------------------------------- URL
def origin_of(url: Any) -> str:
    try:
        p = urlparse(str(url or ""))
    except ValueError:
        return ""
    if not p.scheme or not p.netloc:
        return ""
    return f"{p.scheme}://{p.netloc}".lower()


def url_allowed(url: Any, allow_list: Any, base_url: Any = "") -> bool:
    """URL nằm trong domain_allow_list (so origin) và không trỏ vào endpoint hạ tầng cấm."""
    raw = str(url or "").strip()
    if not raw:
        return False
    target = raw
    if raw.startswith("/") and base_url:
        target = origin_of(base_url) + raw
    if FORBIDDEN_PATH_RE.search(urlparse(target).path or "") or FORBIDDEN_PATH_RE.search(target):
        return False
    origin = origin_of(target)
    if not origin:
        return False
    allowed = []
    if isinstance(allow_list, str):
        allowed = [allow_list]
    elif isinstance(allow_list, (list, tuple, set)):
        allowed = [str(a) for a in allow_list]
    allowed_origins = {origin_of(a) or str(a).lower().rstrip("/") for a in allowed}
    return origin in allowed_origins
