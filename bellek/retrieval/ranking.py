"""Güven, ağırlıklar ve en iyi metin bloğunun seçimi."""

from __future__ import annotations

import re

from .. import constants as C
from .. import textnorm


def confidence(source_type: str, source_status: str) -> float:
    w = C.get(f"w_{source_type}")
    m = C.get(f"m_{source_status}")
    return round(w * m, 4)


def status_mult(source_status: str) -> float:
    return {"fresh": 1.0, "stale": C.get("stale_score_mult"), "missing": C.get("missing_score_mult")}[source_status]


def kind_mult(kind: str, authored_by: str | None) -> float:
    """Kayıt türü çarpanı: tercih/ders öne, otomatik kanca episode'u geriye (yalnız sıralama, kapı değil)."""
    if kind == "preference":
        return C.get("kind_mult_preference")
    if kind == "lesson":
        return C.get("kind_mult_lesson")
    if kind == "episode" and authored_by == "hook":
        return C.get("hook_episode_mult")
    return 1.0


_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


def split_blocks(body: str) -> list[tuple[str, str]]:
    """Gövdeyi Markdown başlıklarından bloklara böler: [(başlık yolu, metin)]."""
    blocks: list[tuple[str, str]] = []
    path: list[tuple[int, str]] = []
    cur: list[str] = []

    def flush():
        txt = "\n".join(cur).strip()
        if txt:
            blocks.append((" > ".join(h for _, h in path), txt))

    for line in body.splitlines():
        m = _HEADING.match(line)
        if m:
            flush()
            cur = []
            lvl = len(m.group(1))
            path = [(l, h) for l, h in path if l < lvl] + [(lvl, m.group(2).strip())]
        else:
            cur.append(line)
    flush()
    return blocks


def _clip(text: str, n: int) -> str:
    """Bloğu sınırda keser ve bunu GÖRÜNÜR işaretler (sessiz kesme yok)."""
    text = " ".join(text.split())
    if len(text) <= n:
        return text
    cut = text[: n - 12]
    sp = max(cut.rfind(". "), cut.rfind("; "), cut.rfind(" "))
    if sp > n // 2:
        cut = cut[:sp]
    return cut.rstrip() + " […truncated]"


def best_block(body: str, text: str, qterms: list[str]) -> tuple[str, str, float]:
    if not body.strip() or body.strip() == text.strip():
        return "", "", 0.0
    T = set(qterms)
    need = min(C.get("min_shared_cap"), len(T))
    best = ("", "", 0.0)
    for heading, btxt in split_blocks(body):
        bterms = textnorm.terms(heading + "\n" + btxt)
        bset = set(bterms)
        shared = len(T & bset)
        if shared == 0:
            continue
        coverage = shared / min(len(T), C.get("block_coverage_cap"))
        if coverage < C.get("block_floor"):
            continue
        if len(T) > 1 and shared < need:
            continue
        freq = sum(1 for t in bterms if t in T) / max(1, len(bterms))
        score = coverage + freq
        if score > best[2]:
            best = (heading, _clip(btxt, C.get("block_max_chars")), score)
    return best
