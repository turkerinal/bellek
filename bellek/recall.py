"""Sözcüksel retrieval: aday → kapı → skor → blok → bütçe (17 §8.5).

Aday kümesi indeksin ters terim tablosundan gelir (B-ağacı; BM25 kullanılmaz).
Skor Python'da: relative-idf ağırlığı, uzunluk-bağımsız KAPI, uzunluk-bağımlı SIRALAMA,
boost eşikten SONRA. Muhasebe değişmezi her koşuda tutar:

    candidates = returned + omitted_budget + omitted_threshold        (D6, Ö4)

Bu modül YAPMAZ: dosya yazmaz, model yüklemez, sorgu metnine özel durum içermez (§6). İsteğe bağlı vektör
katmanı (S-79) ayrı süreçteki sunucuya sorar (vektor.py); yoksa sonuç yalnız sözcükseldir.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import constants as C
from . import index, kisisel, schema, textnorm, vektor, yakinanlam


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

    @property
    def returned(self) -> int:
        return len(self.hits)

    def as_dict(self) -> dict:
        return {
            "query": self.query, "terms": self.terms, "reason": self.reason,
            "candidates": self.candidates, "returned": self.returned,
            "omitted_budget": self.omitted_budget, "omitted_threshold": self.omitted_threshold,
            "omitted": self.omitted_budget + self.omitted_threshold, "deduped": self.deduped,
            "chars": self.chars, "duration_ms": round(self.duration_ms, 2),
            "hits": [{"id": h.id, "kind": h.kind, "scope": h.scope, "text": h.text,
                      "score": round(h.score, 6), "confidence": h.confidence,
                      "source_status": h.source_status, "block": h.block,
                      "block_heading": h.block_heading, **({"explain": h.explain} if h.explain else {})}
                     for h in self.hits],
        }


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


def visible_scopes(scope: str) -> list[str]:
    return sorted({scope, schema.GLOBAL_SCOPE})


_IN_CHUNK = 500  # tek IN listesindeki en çok parametre (SQLite < 3.32 varsayılan sınırı 999)


def _chunks(items: list, n: int = _IN_CHUNK):
    for i in range(0, len(items), n):
        yield items[i:i + n]


_GENISLET_TOPLU_ESIK = 64  # bu kadar terimden çoğunda sözlük bir kez okunur (terim başına 2 sorgu yerine)


def _expand_unknown(conn, terms: list[str]) -> list[str]:
    """Sözlükte hiç geçmeyen terim için önek genişletmesi (kök budayıcının kaçırdığı biçimler).
    Çok terimde (dev istem: on binlerce) sözlük tek sorguyla okunur ve önek aralığı ikili aramayla bulunur;
    seçim kuralı tekil yolla aynıdır: aralıktaki en sık terim, eşitlikte alfabetik ilk."""
    if len(terms) <= _GENISLET_TOPLU_ESIK:
        return _expand_unknown_tekil(conn, terms)
    import bisect
    rows = conn.execute("SELECT term, COUNT(*) c FROM terms GROUP BY term").fetchall()
    # Python str sırası = kod noktası sırası = SQLite BINARY (UTF-8 bayt) sırası; aralık sınırı tekil yolla aynı.
    vocab = sorted((r[0], r[1]) for r in rows)
    keys = [k for k, _ in vocab]
    known = set(keys)
    cache: dict[str, str] = {}
    out = []
    for t in terms:
        if t in known or len(t) < 4:
            out.append(t)
            continue
        if t not in cache:
            lo = bisect.bisect_left(keys, t)
            hi = bisect.bisect_left(keys, t + "￿", lo)
            best = None
            for k, c in vocab[lo:hi]:  # alfabetik sırada: ilk en büyük sayı = eşitlikte alfabetik ilk
                if best is None or c > best[1]:
                    best = (k, c)
            cache[t] = best[0] if best else t
        out.append(cache[t])
    return out


def _expand_unknown_tekil(conn, terms: list[str]) -> list[str]:
    """Terim başına sorgu (az terimde sözlüğü okumaktan ucuz)."""
    out = []
    for t in terms:
        if conn.execute("SELECT 1 FROM terms WHERE term=? LIMIT 1", (t,)).fetchone() or len(t) < 4:
            out.append(t)
            continue
        row = conn.execute("SELECT term, COUNT(*) c FROM terms WHERE term >= ? AND term < ? GROUP BY term ORDER BY c DESC, term LIMIT 1",
                           (t, t + "￿")).fetchone()
        out.append(row["term"] if row else t)
    return out


@dataclass
class _Lex:
    """Sözcüksel aşamanın çıktısı (bütçeden ÖNCE): geçenler skor sırasıyla, tüm adayların id'leri."""
    qterms: list[str]
    passed: list[Hit]
    cand_ids: list[str]
    deduped: int
    reason: str


def search(root: Path, query: str, *, scope: str, now: str, agent: str | None = None, isolate: bool = False,
           kinds: tuple[str, ...] | None = None, limit: int | None = None, budget: int | None = None,
           as_of: str | None = None, exclude_ids: set[str] | frozenset = frozenset(), explain: bool = False,
           session: str = "", log: bool = True, conn=None, mode: str = "strict",
           include_private: bool = False, vector: bool | None = None) -> RecallResult:
    """mode="strict": kanca yolu (çok terimde min_shared=2). mode="explicit": elle sorgu;
    sıkı kapıyı geçemeyen kayıt, sorgunun NADİR bir terimini (r_idf ≥ explicit_term_r_idf,
    df/N ≤ single_term_max_df_ratio) paylaşıyorsa da döner. Hatırlamayı artırır, kesinliği düşürür.

    vector (S-79): None = cihaz ayarına göre (`bellek vektor kur`), False = kapalı. Açıksa sözcüksel ilk
    `vektor_lex_keep` sonucun ardına benzerliği ≥ τ olan vektör sonuçları `vektor_fill` sıraya dek eklenir,
    kalan sözcüksel sonuçlar arkadan gelir. Sunucu yoksa/yanıt vermezse sonuç sözcükseldir (fail-open).
    Geçmiş görünümde (as_of) vektör kullanılmaz: vektörler bugünkü metinden gömülüdür."""
    if mode not in ("strict", "explicit"):
        raise ValueError(f"bilinmeyen mod: {mode}")
    t0 = time.perf_counter()
    # P4: özel kayıt kapalı cihazda (ozel_kayit: hayir; misafirde varsayılan) private ve kişisel kayıt aramaya girmez,
    # `--private` istense de. Tek-dal modunda bağlam boştur, davranış değişmez.
    ozel_kapali = kisisel.cihaz_baglami(root).ozel_kapali
    if ozel_kapali:
        include_private = False
    limit = C.get("recall_limit") if limit is None else limit
    budget = C.get("recall_budget_chars") if budget is None else budget
    own = conn is None
    if own:
        conn = index.connect(root)
    try:
        lx = _lexical(conn, query, scope=scope, now=now, agent=agent, isolate=isolate, kinds=kinds, as_of=as_of,
                      exclude_ids=exclude_ids, explain=explain, mode=mode, include_private=include_private,
                      ozel_kapali=ozel_kapali)
        order = list(lx.passed)
        cand = list(lx.cand_ids)
        use_vec = vector is not False and not as_of and (vector is True or vektor.enabled(root))
        if use_vec:
            order, cand = _merge_vector(root, conn, query, lx, order, cand, scope=scope, agent=agent, isolate=isolate,
                                        kinds=kinds, exclude_ids=exclude_ids, explain=explain, mode=mode,
                                        include_private=include_private, ozel_kapali=ozel_kapali)
        hits, used, omitted_budget = _pack(order, limit, budget)
        omitted_threshold = len(cand) - len(order)
        reason = "ok" if hits else ("budget" if omitted_budget else lx.reason)
        return _finish(conn, log, now, session, query, lx.qterms, hits, len(cand), omitted_budget,
                       omitted_threshold, lx.deduped, reason, t0, used, root=root, scope=scope, mode=mode)
    finally:
        if own:
            conn.close()


def _eligible_sql(scope: str, *, agent, isolate, kinds, include_private, ozel_kapali: bool = False) -> tuple[str, list]:
    """Sözcüksel aramayla AYNI görünürlük süzgeçleri (kapsam/applies_to, gizlilik, tür, ajan, cihaz özel bayrağı)."""
    scopes = visible_scopes(scope)
    sql = (f"AND (m.scope IN ({','.join('?' * len(scopes))}) OR (m.kind='lesson' AND (',' || m.applies_to || ',') LIKE ?)) ")
    args: list = [*scopes, f"%,{scope},%"]
    if not include_private:
        sql += "AND m.visibility != 'private' "
    if ozel_kapali:
        sql += kisisel.ozel_disi_sql("m")
    if kinds:
        sql += f"AND m.kind IN ({','.join('?' * len(kinds))}) "
        args += list(kinds)
    if agent and isolate:
        sql += "AND m.agent = ? "
        args.append(agent)
    elif agent:
        sql += "AND (m.agent IS NULL OR m.agent = ?) "
        args.append(agent)
    return sql, args


def _merge_vector(root, conn, query, lx: _Lex, order: list[Hit], cand: list[str], *, scope, agent, isolate, kinds,
                  exclude_ids, explain, mode, include_private, ozel_kapali=False) -> tuple[list[Hit], list[str]]:
    state = index.validity(conn)
    fsql, fargs = _eligible_sql(scope, agent=agent, isolate=isolate, kinds=kinds, include_private=include_private,
                                ozel_kapali=ozel_kapali)
    ids = [r["id"] for r in conn.execute(f"SELECT m.id FROM notes_meta m WHERE m.action IS NULL AND m.kind != 'doc' {fsql}"
                                         "ORDER BY m.id", fargs)
           if state.get(r["id"]) == "active" and r["id"] not in exclude_ids]
    keep, fill = C.get("vektor_lex_keep"), C.get("vektor_fill")
    strict = mode == "strict"
    tau = C.get("vektor_tau_strict") if strict else C.get("vektor_tau_explicit")
    timeout = (C.get("vektor_timeout_strict_ms") if strict else C.get("vektor_timeout_explicit_ms")) / 1000
    # Deney 5 (2026-12-03): CLI'da proje kapsamlı sorgu proje adıyla gömülür ("<kapsam>: <sorgu>", dil bağımsız);
    # ayar kümelerinde alakasız 521→449, kör v5'te recall@5 aynı. Kancada alakasızı 2 katına çıkardığı için yalnız CLI.
    vquery = f"{scope}: {query}" if not strict and scope and scope != "global" else query
    vhits = vektor.search(root, vquery, ids, tau, fill, timeout)
    if not vhits:
        return order, cand
    head = order[:keep]
    have = {h.id for h in head}
    by_id = {h.id: h for h in order}
    new_ids = [i for i, _ in vhits if i not in by_id]
    rows = {r["id"]: r for r in conn.execute(
        f"SELECT * FROM notes_meta WHERE id IN ({','.join('?' * len(new_ids))})", new_ids)} if new_ids else {}
    out = list(head)
    late: list[Hit] = []  # dolum sırasına sığmayan vektör sonuçları: en sona (limit büyükse görünür)
    for i, sim in vhits:
        if i in have:
            continue
        if i in by_id:
            h = by_id[i]  # sözcüksel olarak da geçmiş: vektör sırasıyla öne alınır
            if explain:
                h.explain["vector"] = round(sim, 4)
        elif i in rows:
            r = rows[i]
            heading, block, _ = best_block(r["body"], r["text"], lx.qterms)
            h = Hit(r["id"], r["kind"], r["scope"], r["text"], round(sim, 6),
                    confidence(r["source_type"], r["source_status"]), r["source_status"], r["created"], block, heading,
                    {"vector": round(sim, 4), "tau": tau} if explain else {}, r["authored_by"])
        else:
            continue
        (out if len(out) < fill else late).append(h)
        have.add(i)
    out += [h for h in order if h.id not in have] + late
    cset = set(cand)
    cand = cand + [h.id for h in out if h.id not in cset]
    return out, cand


def _pack(order: list[Hit], limit: int, budget: int) -> tuple[list[Hit], int, int]:
    hits: list[Hit] = []
    used = 0
    omitted_budget = 0
    chosen_sets: list[tuple[set, str]] = []
    for h in order:
        # Neredeyse aynı iddia (aynı olayın iki kaynaktan kaydı) bütçeyi iki kez yemesin:
        # daha yüksek skorlu kalır, diğeri teslim edilmez ve bütçe dışı sayılır (muhasebe korunur).
        hs = textnorm.term_set(h.text)
        # Kaynak durumu farklıysa (taze/bayat ikizler) ikisi de görünür: bayatlık bilgisi kaybolmaz (D4).
        if hs and any(st_ == h.source_status and len(hs & o) / len(hs | o) >= C.get("dup_jaccard") for o, st_ in chosen_sets):
            omitted_budget += 1
            continue
        size = len(h.render()) + 1
        if len(hits) >= limit or used + size > budget:
            omitted_budget += 1
            continue
        hits.append(h)
        chosen_sets.append((hs, h.source_status))
        used += size
    return hits, used, omitted_budget


def _lexical(conn, query: str, *, scope: str, now: str, agent, isolate, kinds, as_of, exclude_ids, explain, mode,
             include_private, ozel_kapali=False) -> _Lex:
    qterms = list(dict.fromkeys(textnorm.terms(query)))
    if not qterms:
        return _Lex([], [], [], 0, "no_terms")
    qterms = list(dict.fromkeys(_expand_unknown(conn, qterms)))
    # S-137: yakın anlam alternatifleri (kapı terim sayısını değiştirmez; eşleşme yoksa yol eskisiyle aynıdır).
    alts = yakinanlam.alternatifler(qterms)
    alt_terms = [t for t in dict.fromkeys(x for lst in alts.values() for a in lst for x in a) if t not in qterms]
    all_terms = qterms + alt_terms
    state = index.validity(conn, as_of)
    # Unutulan kayıt korpus sayısına da girmez: terimleri zaten indeksten silinmiştir, ama
    # df/n_docs oranları sızmasın (S-58).
    n_docs = sum(1 for v in state.values() if v not in ("meta", "forgotten")) or 1
    df = {r["term"]: r["c"] for part in _chunks(all_terms) for r in conn.execute(
        f"SELECT t.term, COUNT(*) c FROM terms t JOIN notes_meta m ON m.id=t.id WHERE m.action IS NULL AND t.term IN ({','.join('?' * len(part))}) GROUP BY t.term",
        part)}
    idf_max = math.log((n_docs + 1) / 2) + 1
    r_idf = {t: (math.log((n_docs + 1) / (df.get(t, 0) + 1)) + 1) / idf_max for t in all_terms}
    fsql, fargs = _eligible_sql(scope, agent=agent, isolate=isolate, kinds=kinds, include_private=include_private,
                                ozel_kapali=ozel_kapali)
    # Dev sorguda (on binlerce benzersiz terim) tek IN listesi SQLite değişken sınırını aşar ("too many SQL
    # variables"; varsayılan 32766, eski sürümlerde 999): terimler parçalara bölünür, ortak terim sayısı toplanır.
    # Bir terim bir notta en çok bir satırdır, dolayısıyla parça toplamları tek sorgunun COUNT'una eşittir.
    shared_n: dict[str, int] = {}
    created: dict[str, str] = {}
    for part in _chunks(all_terms):
        sql = (f"SELECT m.id, m.created, COUNT(t.term) shared FROM terms t JOIN notes_meta m ON m.id=t.id "
               f"WHERE t.term IN ({','.join('?' * len(part))}) AND m.action IS NULL " + fsql)
        args: list = [*part, *fargs]
        if as_of:
            sql += "AND m.created <= ? AND m.valid_from <= ? "
            args += [as_of, as_of]
        sql += "GROUP BY m.id"
        for r in conn.execute(sql, args):
            shared_n[r["id"]] = shared_n.get(r["id"], 0) + r["shared"]
            created[r["id"]] = r["created"] or ""
    # Sıra: shared DESC, created DESC, id ASC (kararlı sıralamalar sondan başa).
    order = sorted(shared_n)
    order.sort(key=lambda i: created[i], reverse=True)
    order.sort(key=lambda i: shared_n[i], reverse=True)
    # S-74: aday tavanı (candidate_cap) durum süzgecinden SONRA uygulanır; yoksa çok sayıda superseded/arşivli
    # eşleşme aktif kayıtları tavanın dışına iterdi. Önce yalnız id sırası alınır, tam satırlar tavandan sonra.
    ids = [i for i in order if state.get(i) == "active"]
    ids = ids[:C.get("candidate_cap")]
    full = {r["id"]: r for r in conn.execute(
        f"SELECT * FROM notes_meta WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
    rows = [full[i] for i in ids]
    deduped = sum(1 for r in rows if r["id"] in exclude_ids)
    rows = [r for r in rows if r["id"] not in exclude_ids]
    if not rows:
        return _Lex(qterms, [], [], deduped, "no_candidates")
    # Ayırt edici terimler: notların en çok `single_term_max_df_ratio` kadarında geçenler.
    # Kapı yalnız bunları sayar; her yerde geçen kelimeler (dolgu) eşiği tek başına
    # geçiremez (denetim bulgusu: iki-üç sıradan kelime Σr_idf ≥ g_multi'yi geçiyordu).
    disc_cap = max(C.get("single_term_max_df_ratio") * n_docs, C.get("disc_min_df_abs"))
    disc = {t for t in qterms if df.get(t, 0) <= disc_cap}
    if not disc:
        return _Lex(qterms, [], [r["id"] for r in rows], deduped, "below_threshold")
    need = min(C.get("min_shared_cap"), len(disc))
    passed: list[Hit] = []
    today = now[:10]
    # S-74: aday başına ayrı sorgu yerine tek sorguyla toplu terim kümeleri.
    vsets: dict[str, set] = {r["id"]: set() for r in rows}
    for x in conn.execute(f"SELECT id, term FROM terms WHERE id IN ({','.join('?' * len(vsets))})", list(vsets)):
        vsets[x["id"]].add(x["term"])
    syn_w = C.get("yakin_anlam_agirlik")
    # S-138 yedek eşleşme: çok terimli sorguda (ayırt edici ≥ 2), tek güçlü ortak kavram.
    yedek_acik = len(disc) >= 2 and mode in C.get("yedek_modlar")
    yedek_r = C.get("yedek_terim_r_idf")
    yedek: list = []
    for r in rows:
        vset = vsets[r["id"]]
        shared = [t for t in qterms if t in vset]
        val = {t: r_idf[t] for t in shared}
        shared_disc = [t for t in shared if t in disc]
        syn_hit: dict[str, tuple[str, ...]] = {}
        if alts:
            for t in qterms:
                if t in vset or t not in alts:
                    continue
                cands = [a for a in alts[t] if all(x in vset for x in a)]
                if not cands:
                    continue
                a = max(cands, key=lambda a: (max(r_idf[x] for x in a), a))
                syn_hit[t] = a
                val[t] = syn_w * max(r_idf[x] for x in a)
                if min(df.get(x, 0) for x in a) <= disc_cap:
                    shared_disc.append(t)
            if syn_hit:
                shared = [t for t in qterms if t in val]
                shared_disc = [t for t in shared if t in shared_disc]
        s_r = sum(val[t] for t in shared)
        if len(qterms) == 1:
            ok = bool(shared_disc) and s_r >= C.get("g_single")
        else:
            ok = len(shared_disc) >= need and s_r >= C.get("g_multi")
        if not ok and mode == "explicit":
            ok = any(val[t] >= C.get("explicit_term_r_idf") for t in shared_disc)
        if not ok:
            # S-138: kapıyı tek ortak kavramla kaçıran kayıt yedek adaydır; yalnız sonuç yok/çok azsa kullanılır.
            if yedek_acik and shared_disc and max(val[t] for t in shared_disc) >= yedek_r:
                yedek.append((r, vset, shared, val, syn_hit, s_r))
            continue
        passed.append(_hit(r, vset, shared, val, syn_hit, s_r, qterms, need, disc, today, explain))
    if yedek and len(passed) < C.get("yedek_az_esik"):
        mult = C.get("yedek_agirlik")
        extra = [_hit(r, vset, shared, val, syn_hit, s_r, qterms, need, disc, today, explain, yedek=mult)
                 for r, vset, shared, val, syn_hit, s_r in yedek]
        extra.sort(key=lambda h: (-h.score, _neg(h.created), h.id))
        extra = extra[:C.get("yedek_en_cok")]
    else:
        extra = []
    # Yedek isabetler her zaman asıl isabetlerin ARKASINDA durur (skorları ne olursa olsun).
    passed.sort(key=lambda h: (-h.score, _neg(h.created), h.id))
    passed += extra
    return _Lex(qterms, passed, [r["id"] for r in rows], deduped, "below_threshold")


def _hit(r, vset, shared, val, syn_hit, s_r, qterms, need, disc, today, explain, yedek: float = 0.0) -> Hit:
    """Kapıdan geçen (ya da yedek, S-138) kaydın skoru ve isabeti. yedek > 0: skor bu katla çarpılır."""
    title_terms = textnorm.term_set(r["text"])
    s_title = sum(val[t] for t in shared if t in title_terms or (t in syn_hit and all(x in title_terms for x in syn_hit[t])))
    weight = (s_r + C.get("title_weight") * s_title) / math.log(10 + len(vset))
    score = weight * status_mult(r["source_status"]) * kind_mult(r["kind"], r["authored_by"])
    # İsim = yapısal ad alanları (entity/attribute/skill). id slug'ı metinden türediği
    # için DAHİL DEĞİL: dahil edilirse her eşleşen kayıt aynı boost'u alır (ölü boost).
    name_terms = textnorm.term_set(" ".join(filter(None, [r["entity"], r["attribute"], r["skill_name"]])))
    name_score = len(set(qterms) & name_terms) / len(qterms)
    unit = C.get("boost_unit")
    boost = C.get("boost_name") * unit * name_score
    if r["kind"] == "task":
        if r["task_state"] in ("done", "cancelled"):
            boost += C.get("boost_done_task") * unit
        elif r["due"] and r["due"][:10] <= today:
            boost += C.get("boost_due_task") * unit
    score += boost
    bq = [syn_hit[t][0] if t in syn_hit else t for t in qterms] if syn_hit else qterms
    heading, block, _ = best_block(r["body"], r["text"], bq)
    ex = {}
    if explain:
        ex = {"shared": shared, "r_idf": {t: round(val[t], 4) for t in shared}, "sum_r_idf": round(s_r, 4),
              "len_V": len(vset), "weight": round(weight, 4), "status_mult": status_mult(r["source_status"]),
              "kind_mult": kind_mult(r["kind"], r["authored_by"]),
              "boost": round(boost, 4), "gate": "single" if len(qterms) == 1 else f"multi(min_shared={need})", "discriminative": sorted(disc)}
        if syn_hit:
            ex["yakin_anlam"] = {t: list(a) for t, a in syn_hit.items()}
    if yedek:
        score *= yedek
        if explain:
            ex["yedek"] = yedek
    return Hit(r["id"], r["kind"], r["scope"], r["text"], score,
                      confidence(r["source_type"], r["source_status"]), r["source_status"],
                      r["created"], block, heading, ex, r["authored_by"])


def _neg(created: str) -> tuple:
    # created DESC için: karakter kodlarını tersle (deterministik, karşılaştırılabilir).
    return tuple(-ord(c) for c in created)


def _finish(conn, log, now, session, query, qterms, hits, candidates, ob, ot, deduped, reason, t0, chars=0, *,
            root=None, scope="", mode="") -> RecallResult:
    assert candidates == len(hits) + ob + ot, "muhasebe değişmezi bozuldu"
    dur = (time.perf_counter() - t0) * 1000
    res = RecallResult(query, qterms, hits, candidates, ob, ot, deduped, reason, chars, dur)
    if log:
        # reason: her karar (teslim ya da susma) nedeniyle gözlenebilir — no_terms / no_candidates /
        # below_threshold / budget / ok. `bellek status` boş sonuçları nedene göre döker.
        # N0: kalıcı telemetri (yeniden kurmada taşınır). Ham sorgu = kullanıcının prompt'u; yalnız
        # policy.json `telemetry.recall_query_text: true` ile saklanır. Varsayılan: özet + terimler.
        raw = query[:500] if index.recall_text_allowed(root) else ""
        conn.execute(f"INSERT INTO recall_log({','.join(index.RECALL_LOG_COLS)}) VALUES({','.join('?' * len(index.RECALL_LOG_COLS))})",
                     (now, session, raw, candidates, len(hits), ob, ot, hits[0].score if hits else None, dur, reason,
                      index.query_hash(query), index.safe_terms(query), scope, mode, ",".join(h.id for h in hits)))
        cap = C.get("recall_log_max_rows")
        conn.execute("DELETE FROM recall_log WHERE rowid <= (SELECT MAX(rowid) FROM recall_log) - ?", (cap,))
        conn.commit()
    return res
