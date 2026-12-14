"""Đọc quy chế dạng '<điều kiện>: dùng <lựa chọn>, nhận tại <lựa chọn>' và đối chiếu hồ sơ (helper) — Owner: Role C.

Không biết trước trục phân loại: điều kiện số ('trước/từ … trở đi/sau/dưới …' + một số) so với trường số trong hồ sơ
có từ trùng với điều kiện; điều kiện chữ so khớp với giá trị hồ sơ. Chỉ trả kết quả khi DUY NHẤT một dòng thoả —
còn lại trả None để agent_loop hỏi model (Structured Choice) thay vì đoán.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

from harness.agent import aria_utils as AU

NEGATION_STEMS = ("tuyet doi khong", "khong duoc", "cam dung", "khong dung", "nghiem cam", "never", "do not")
LT_STEMS = ("truoc", "duoi", "nho hon", "it hon", "chua den", "khong toi")
LE_STEMS = ("toi da", "khong qua", "den het")
GT_STEMS = ("sau", "tren", "lon hon", "nhieu hon", "vuot")
GE_STEMS = ("tro di", "tro len", "it nhat", "toi thieu", "tu nam", "tu muc", "bat dau tu")
STOP = {"an", "ban", "in", "cua", "va", "la", "cac", "nhung", "duoc", "khi", "voi", "the", "o", "tai", "tu", "den"}
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")


def _num(s: str) -> float | None:
    m = NUM_RE.search(str(s or "").replace(".", "").replace(",", "."))
    return float(m.group(0)) if m else None


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", AU.fold(s)) if w not in STOP and len(w) > 1}


def rule_lines(notes: Mapping[str, str] | Iterable[str]) -> list[str]:
    texts = list(notes.values()) if isinstance(notes, Mapping) else list(notes)
    out: list[str] = []
    for t in texts:
        for ln in str(t or "").splitlines():
            ln = ln.strip()
            if ":" in ln and len(ln) >= 12 and ln not in out:
                out.append(ln)
            elif AU.has_any(ln, NEGATION_STEMS) and ln not in out:
                out.append(ln)
    return out


def forbidden_options(lines: Iterable[str], options: Iterable[str]) -> set[str]:
    bad = set()
    for ln in lines:
        if AU.has_any(ln.split(":", 1)[0], NEGATION_STEMS) or (":" not in ln and AU.has_any(ln, NEGATION_STEMS)):
            for o in options:
                if AU.fold(o) and AU.fold(o) in AU.fold(ln):
                    bad.add(o)
    return bad


def _cond_holds(cond: str, dossier: Mapping[str, str]) -> bool | None:
    """True/False nếu đánh giá được điều kiện; None nếu không chắc."""
    n = _num(cond)
    if n is not None:
        numeric = {t: _num(v) for t, v in dossier.items() if _num(v) is not None and not AU.CODE_RE.search(str(v))}
        if not numeric:
            return None
        cw = _words(cond)
        scored = sorted(numeric, key=lambda t: len(_words(t) & cw), reverse=True)
        field = scored[0] if len(numeric) == 1 or len(_words(scored[0]) & cw) > len(_words(scored[1]) & cw) else None
        if field is None:
            return None
        val = numeric[field]
        if val is None:
            return None
        if AU.has_any(cond, GE_STEMS):
            return val >= n
        if AU.has_any(cond, LE_STEMS):
            return val <= n
        if AU.has_any(cond, LT_STEMS):
            return val < n
        if AU.has_any(cond, GT_STEMS):
            return val > n
        return None
    cw = _words(cond)
    if not cw:
        return None
    best = max((len(cw & _words(v)) for v in dossier.values()), default=0)
    return True if best >= 2 else None


def choose(lines: list[str], dossier: Mapping[str, str], options: list[str]) -> tuple[str | None, str]:
    """Chọn đúng 1 option theo quy chế; trả (option|None, lý do)."""
    real = [o for o in options if o and not AU.fold(o).startswith(("—", "-", "chon", "--"))]
    if not real or not lines or not dossier:
        return None, "thiếu quy chế/hồ sơ/lựa chọn"
    bad = forbidden_options(lines, real)
    hits: list[tuple[str, str]] = []
    unknown = 0
    for ln in lines:
        if ":" not in ln:
            continue
        cond, act = ln.split(":", 1)
        if AU.has_any(cond, NEGATION_STEMS):
            continue
        in_line = [o for o in real if AU.fold(o) in AU.fold(act) and o not in bad]
        if not in_line:
            continue
        opt = max(in_line, key=len)
        holds = _cond_holds(cond, dossier)
        if holds is None:
            unknown += 1
        elif holds:
            hits.append((opt, ln))
    if len(hits) == 1 and unknown == 0:
        return hits[0][0], f"quy chế: «{hits[0][1][:90]}»"
    return None, f"không chắc (khớp={len(hits)}, chưa rõ={unknown})"
