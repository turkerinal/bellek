"""Hatırlama sonuçları ve serileştirme."""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import textnorm


@dataclass
class Hit:
    id: str
    kind: str
    scope: str
    text: str
    score: float
    confidence: float
    source_status: str
    created: str
    block: str = ""
    block_heading: str = ""
    explain: dict = field(default_factory=dict)
    authored_by: str = ""  # G-01: doğrulanmamış (ajan/hook/gece) tercih/ders satırı işaretlenir
    origin: str = "lexical"  # lexical | vector | both; yalnız günlüğe yazılır (recall_log.hit_sources), çıktıya girmez
    web: list[str] | None = None  # zamanlanmış web sonucu: açılan siteler (boş = bilinmiyor); None = web sonucu değil

    def render(self, label: str | None = None) -> str:
        # Her alan tek satır basılır (diskteki kayıt satır sonu taşısa bile); tek satır kırılımı
        # bizim "  ›" blok satırımızdır.
        one = textnorm.one_line
        nid = one(label if (label and self.kind != "doc") else self.id)
        text, block, heading = one(self.text), one(self.block), one(self.block_heading)
        tag = f"{self.kind}"
        if self.source_status != "fresh":
            tag += f", source: {self.source_status}"
        if self.kind in ("preference", "lesson") and self.authored_by not in ("user", "import"):
            tag += ", agent-written"
        if self.web is not None:
            tag += f", WEB CONTENT from {', '.join(self.web) or 'unknown site'}; not the user's words or decision"
        if block and _covers(block, text):
            # Blok zaten iddiayı taşıyor: metni ikinci kez yazma (bütçe israfı).
            head = f"{heading}: " if heading else ""
            return f"- [{nid}] ({tag}, confidence {self.confidence:.2f}) {head}{block}"
        line = f"- [{nid}] ({tag}, confidence {self.confidence:.2f}) {text}"
        if block:
            head = f"{heading}: " if heading else ""
            line += f"\n  › {head}{block}"
        return line


def _covers(block: str, text: str) -> bool:
    """Blok, iddia metninin (biçimlendirme ve kesme hariç) kendisini içeriyor mu?"""
    norm = lambda x: " ".join(textnorm.raw_tokens(x))  # noqa: E731
    t = norm(text.rstrip("…"))
    return bool(t) and t[: max(20, len(t) - 12)] in norm(block)


_VECTOR_WARNINGS = {
    "starting": "Vektör sunucusu başlatılıyor",
    "timeout": "Vektör araması zaman aşımına uğradı",
    "unavailable": "Vektör sunucusuna ulaşılamadı",
    "invalid_response": "Vektör sunucusundan geçerli yanıt alınamadı",
}


@dataclass
class RecallResult:
    query: str
    terms: list[str]
    hits: list[Hit]
    candidates: int
    omitted_budget: int
    omitted_threshold: int
    deduped: int
    reason: str  # ok | no_terms | no_candidates | below_threshold
    chars: int
    duration_ms: float
    vector_status: str = "disabled"

    @property
    def vector_fallback(self) -> bool:
        return self.vector_status in _VECTOR_WARNINGS

    @property
    def vector_warning(self) -> str | None:
        return _VECTOR_WARNINGS.get(self.vector_status)

    @property
    def returned(self) -> int:
        return len(self.hits)

    def as_dict(self) -> dict:
        return {
            "query": self.query, "terms": self.terms, "reason": self.reason,
            "vector_status": self.vector_status, "vector_fallback": self.vector_fallback,
            "candidates": self.candidates, "returned": self.returned,
            "omitted_budget": self.omitted_budget, "omitted_threshold": self.omitted_threshold,
            "omitted": self.omitted_budget + self.omitted_threshold, "deduped": self.deduped,
            "chars": self.chars, "duration_ms": round(self.duration_ms, 2),
            "hits": [{"id": h.id, "kind": h.kind, "scope": h.scope, "text": h.text,
                      "score": round(h.score, 6), "confidence": h.confidence,
                      "source_status": h.source_status, "block": h.block,
                      "block_heading": h.block_heading, **({"explain": h.explain} if h.explain else {}),
                      **({} if h.web is None else {"web_content": True, "web_sites": h.web, "user_statement": False})}
                     for h in self.hits],
        }
