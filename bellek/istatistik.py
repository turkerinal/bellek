"""Model, efor, kullanım ve kota istatistiği (yerel, anonim, ek model çağrısı yok).

Tur sonu kancası (`tur_sonu`) yalnız bu oturumun SON TURDAN BERİ eklenen adımlarını hostun kendi yerel kaydından
okur (imleç oturum durumunda; geçmiş taranmaz) ve `log/istatistik.jsonl` günlüğüne gruplanmış satır ekler.
`bellek istatistik` bu günlüğü özetler (`ozet`, `metin`).

Okunan kaynaklar (salt okunur):
- Claude Code: kancanın verdiği `transcript_path` (model, açık `effort`, usage, kota reddi).
- Codex: `transcript_path` (turn_context modeli/eforu, token_count, rate_limits).
- OpenCode 2: yerel `opencode.db` (`session_message`; varyant, token, hata, Claude `rateLimit` pencereleri);
  alt ajan oturumları köke bağlanır.
agy ve Hermes kancaları model bilgisi taşımaz: adımları kapsam dışı. Kota pencereleri günlük taramayla da gelir
(`kota_yaz`, S-208).

Mahremiyet: sohbet metni, hata iletisi, hesap kimliği ya da sağlayıcı adı yazılmaz. Bilinen genel sağlayıcılar
adıyla, kullanıcı tanımlı sağlayıcılar kasaya özgü anahtarla özetlenmiş takma adla (`ozel-xxxxxx`) yazılır.
Bilinmeyen efor `null` kalır; kota nedeni yalnız kanıtla (aynı oturumda limit hatası ya da ≥%95 kota) verilir.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import audit

DOSYA = "istatistik.jsonl"
OKUMA_TAVANI = 8 << 20  # bir turda okunacak en çok yeni bayt; aşılırsa atlanır ve "atla" satırı yazılır
SATIR_TAVANI = 5000
EFORLAR = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
BILINEN = {
    "claude-agent": "claude", "anthropic": "anthropic-api", "openai": "openai", "opencode-go": "opencode-go",
    "opencode": "opencode-zen", "google": "google", "google-vertex": "google-vertex", "github-copilot": "github-copilot",
    "openrouter": "openrouter", "nvidia": "nvidia", "deepseek": "deepseek", "mistral": "mistral", "xai": "xai",
    "groq": "groq", "amazon-bedrock": "amazon-bedrock", "azure": "azure", "lmstudio": "yerel", "ollama": "yerel",
}
KOTA_HATALARI = ("provider.rate-limit", "provider.quota", "provider.go-limit")
PENCERE = {"five_hour": "5s", "seven_day": "7g", "seven_day_opus": "7g-opus", "seven_day_sonnet": "7g-sonnet"}
# OpenCode `claude-agent` Claude Agent SDK'yı çağırır; aynı çağrı Claude Code dökümüne bu giriş noktalarıyla düşer.
# OpenCode tarafında sayılır, burada atlanır (çift sayım yok).
KOPYA_GIRIS = ("opencode", "sdk-ts")


def kapali() -> bool:
    return os.environ.get("BELLEK_ISTATISTIK") == "0"


def _iso(ms: float | None, yedek: str) -> str:
    if not ms:
        return yedek
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ms(ts: str | None) -> float | None:
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp() * 1000
    except ValueError:
        return None


def _model(m) -> str:
    return re.sub(r"[^A-Za-z0-9._:/+-]", "", str(m or ""))[:64] or "?"


def _efor(e) -> str | None:
    e = str(e or "").lower()
    return e if e in EFORLAR else None


def _anahtar(root: Path, st: dict) -> str:
    """Takma ad anahtarı: kasa deposunun ilk commit'i (cihazlar arası aynı, yeni dosya yok). Depo yoksa boş."""
    if "istat_anahtar" not in st:
        try:
            r = subprocess.run(["git", "rev-list", "--max-parents=0", "HEAD"], cwd=root, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=2)
            st["istat_anahtar"] = (r.stdout.split() or [""])[-1] if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            st["istat_anahtar"] = ""
    return st["istat_anahtar"]


def havuz(saglayici: str, root: Path, st: dict) -> str:
    s = str(saglayici or "")
    if s in BILINEN:
        return BILINEN[s]
    if not s:
        return "?"
    return "ozel-" + hmac.new(_anahtar(root, st).encode(), s.encode("utf-8", "replace"), hashlib.sha256).hexdigest()[:6]


# --------------------------------------------------------------------------- okuyucular
# Her okuyucu adım listesi döndürür: {ts, alt, p, m, e, tok[5], hata: None|"kota"|"diger", red: {...}|None,
# kota: [(pencere, yüzde 0-1, sıfırlama epoch sn)], elle: bool}

def _durum_izi(st: dict) -> str:
    return json.dumps({k: v for k, v in st.items() if k.startswith("istat_")}, sort_keys=True)


def _yeni_satirlar(path, st: dict, ad: str, sonuc: dict) -> list[str]:
    try:
        p = Path(path).expanduser()
        boy = p.stat().st_size
    except (OSError, TypeError, ValueError):
        return []
    ofs = st.get(ad)
    if not isinstance(ofs, int) or ofs > boy:
        ofs = 0
    if boy == ofs:
        return []
    if boy - ofs > OKUMA_TAVANI:
        st[ad] = boy
        sonuc["atla"] = "buyuk"
        return []
    with open(p, "rb") as f:
        f.seek(ofs)
        veri = f.read(boy - ofs)
    son = veri.rfind(b"\n") + 1
    if son:
        st[ad] = ofs + son
    return veri[:son].decode("utf-8", "replace").splitlines()


def _claude(path, st: dict, sonuc: dict) -> list[dict]:
    adimlar: dict[str, dict] = {}
    for line in _yeni_satirlar(path, st, "istat_ofs", sonuc):
        if '"assistant"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("type") != "assistant" or d.get("entrypoint") in KOPYA_GIRIS:
            continue
        msg = d.get("message") or {}
        ts = _ms(d.get("timestamp"))
        if d.get("isApiErrorMessage"):
            q = d.get("quotaLimits") or (d.get("apiErrorParams") or {}).get("rate_limit_info") or {}
            kota = d.get("error") == "rate_limit"
            a = {"ts": ts, "alt": bool(d.get("isSidechain")), "p": "claude", "m": None, "yalniz": True,
                 "hata": "kota" if kota else "diger",
                 "red": {"pen": PENCERE.get(q.get("rateLimitType")), "tip": "rate_limit", "s": q.get("resetsAt")}
                 if kota else None}
            adimlar[f"hata:{d.get('uuid') or len(adimlar)}"] = a
            continue
        if msg.get("model") in (None, "<synthetic>"):
            continue
        u = msg.get("usage") or {}
        adimlar[msg.get("id") or d.get("requestId") or str(len(adimlar))] = {
            "ts": ts, "alt": bool(d.get("isSidechain")), "p": "claude", "m": msg.get("model"), "e": d.get("effort"),
            "tok": [u.get("input_tokens") or 0, u.get("output_tokens") or 0, 0, u.get("cache_read_input_tokens") or 0,
                    u.get("cache_creation_input_tokens") or 0]}
    return _hatalari_bagla(list(adimlar.values()))


def _hatalari_bagla(adimlar: list[dict]) -> list[dict]:
    """Model alanı olmayan hata/ret kaydı bir önceki adımın sonucudur; ona bağlanır (önceki yoksa tek başına kalır)."""
    out: list[dict] = []
    for a in adimlar:
        once = next((b for b in reversed(out) if b.get("alt") == a.get("alt") and not b.get("yalniz")), None)
        if a.get("yalniz") and once:  # aynı zincirin (kök ya da alt ajan) önceki adımı
            once["hata"] = once.get("hata") or a["hata"]
            if a.get("red"):
                once["red"] = a["red"]
            continue
        out.append(a)
    return out


def _codex(path, st: dict, sonuc: dict) -> list[dict]:
    out = []
    model, efor = st.get("istat_cx_model"), st.get("istat_cx_efor")
    for line in _yeni_satirlar(path, st, "istat_ofs", sonuc):
        if '"turn_context"' not in line and '"token_count"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        p = d.get("payload") or {}
        if d.get("type") == "turn_context":
            model, efor = p.get("model"), p.get("effort") or p.get("reasoning_effort")
            continue
        if p.get("type") != "token_count":
            continue
        lu = (p.get("info") or {}).get("last_token_usage")
        rl = p.get("rate_limits") or {}
        kota = []
        for k in ("primary", "secondary"):
            w = rl.get(k) or {}
            if isinstance(w.get("used_percent"), (int, float)):
                dk = w.get("window_minutes")
                kota.append(({300: "5s", 10080: "7g"}.get(dk, f"{dk}dk"), w["used_percent"] / 100, w.get("resets_at")))
        if not lu:
            continue
        inp, cr = lu.get("input_tokens") or 0, lu.get("cached_input_tokens") or 0
        ak = lu.get("reasoning_output_tokens") or 0
        red = rl.get("rate_limit_reached_type")
        out.append({"ts": _ms(d.get("timestamp")), "alt": False, "p": "openai", "m": model, "e": efor,
                    "tok": [max(inp - cr, 0), max((lu.get("output_tokens") or 0) - ak, 0), ak, cr, 0], "kota": kota,
                    "hata": "kota" if red else None,
                    "red": {"pen": None, "tip": "rate_limit_reached", "s": None} if red else None})
    st["istat_cx_model"], st["istat_cx_efor"] = model, efor
    return out


def opencode_db() -> Path:
    if os.environ.get("BELLEK_OPENCODE_DB"):
        return Path(os.environ["BELLEK_OPENCODE_DB"])
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / "opencode" / "opencode.db"


_OC_SORGU = """
WITH RECURSIVE t(id, d) AS (SELECT ?, 0 UNION ALL
  SELECT s.id, t.d + 1 FROM session_v2 s JOIN t ON s.parent_id = t.id WHERE t.d < 4)
SELECT m.id, m.session_id, m.type, m.time_created, m.data
FROM t CROSS JOIN session_message m
WHERE m.session_id = t.id AND m.time_created > ? AND m.type IN ('assistant', 'model-switched', 'compaction')
ORDER BY m.time_created, m.seq LIMIT ?"""


def _opencode(sid: str, root: Path, st: dict, sonuc: dict) -> list[dict]:
    db = opencode_db()
    if not db.is_file():
        return []
    imlec = st.get("istat_oc_ts") if isinstance(st.get("istat_oc_ts"), (int, float)) else 0
    gorulen = set(st.get("istat_oc_gor") or [])
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1.0)
        try:
            rows = con.execute(_OC_SORGU, (sid, imlec, SATIR_TAVANI)).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        sonuc["atla"] = "okunamadi"
        return []
    if not rows:
        return []
    out, bitmemis, sayilan = [], [], []
    elle = False
    for mid, msid, tip, tc, data in rows:
        if mid in gorulen:
            sayilan.append((tc, mid))
            continue
        try:
            d = json.loads(data)
        except ValueError:
            continue
        if tip == "model-switched":
            if msid == sid:
                elle = True
            sayilan.append((tc, mid))
            continue
        hata = d.get("error") or None
        if not hata and not (d.get("time") or {}).get("completed") and tip == "assistant":
            bitmemis.append(tc)  # adım sürüyor (arka plan alt ajanı): sonraki turda sayılır
            continue
        m, t = d.get("model") or {}, d.get("tokens") or {}
        c = t.get("cache") or {}
        a = {"ts": tc, "alt": msid != sid, "sik": tip == "compaction", "p": m.get("providerID"), "m": m.get("id"),
             "e": m.get("variant") if tip == "assistant" else None, "elle": elle and msid == sid,
             "tok": [t.get("input") or 0, t.get("output") or 0, t.get("reasoning") or 0, c.get("read") or 0,
                     c.get("write") or 0]}
        if msid == sid:
            elle = False
        if isinstance(hata, dict):
            kota = hata.get("type") in KOTA_HATALARI or hata.get("status") in (429, 402)
            a["hata"] = "kota" if kota else "diger"
            if kota:
                a["red"] = {"pen": None, "tip": str(hata.get("type") or hata.get("status"))[:32], "s": None}
        rl = (d.get("native") or {}).get("rateLimit") or {}
        a["kota"] = [(PENCERE.get(k, k[:16]), w.get("utilization"), w.get("resetsAt"))
                     for k, w in (rl.get("unifiedWindows") or {}).items()
                     if isinstance(w, dict) and isinstance(w.get("utilization"), (int, float))]
        out.append(a)
        sayilan.append((tc, mid))
    if len(rows) >= SATIR_TAVANI:
        sonuc["atla"] = "tavan"
    yeni = min(bitmemis) - 1 if bitmemis else max([imlec] + [r[3] for r in rows])
    st["istat_oc_ts"] = yeni
    # İmleç bitmemiş adımın önünde kalırsa ondan sonra sayılmış adımlar yeniden gelir: kimlikleriyle atlanır.
    st["istat_oc_gor"] = [mid for tc, mid in sayilan if tc > yeni][-SATIR_TAVANI:]
    return out


# --------------------------------------------------------------------------- tur sonu

def tur_sonu(root: Path, host: str, payload: dict, st: dict, now: str, kaynak: str = "oturum") -> bool:
    """Bu turun yeni adımlarını günlüğe ekler. Döner: oturum durumu (imleç) değişti mi. Hata yükseltir;
    çağıran fail-open sayar."""
    if kapali() or host not in ("claude", "codex", "opencode"):
        return False
    once = _durum_izi(st)
    sonuc: dict = {}
    if host == "claude":
        adimlar = _claude(payload.get("transcript_path"), st, sonuc)
    elif host == "codex":
        adimlar = _codex(payload.get("transcript_path"), st, sonuc)
    else:
        sid = payload.get("session_id")
        adimlar = _opencode(sid, root, st, sonuc) if isinstance(sid, str) and sid else []
    yol = Path(root) / "log" / DOSYA
    o = st.get("key") or "?"
    if sonuc.get("atla"):
        audit._append_line(yol, {"ts": now, "t": "atla", "h": host, "neden": sonuc["atla"]})
    if not adimlar:
        return _durum_izi(st) != once
    for a in adimlar:
        a["p"] = havuz(a.get("p"), root, st) if host == "opencode" else a.get("p")
        a["m"] = _model(a.get("m"))
        a["e"] = _efor(a.get("e"))
    satirlar = _gecisler(adimlar, st, host, o, now)
    gruplar: dict[tuple, dict] = {}
    for a in adimlar:
        if a.get("red"):
            satirlar.append({"ts": _iso(a.get("ts"), now), "t": "red", "h": host, "o": o, "p": a["p"], **a["red"]})
        if a.get("yalniz"):  # önceki adımı bu turda olmayan ret/hata: adım sayılmaz
            continue
        r = "sik" if a.get("sik") else ("alt" if a.get("alt") else "kok")
        g = gruplar.setdefault((r, a["p"], a["m"], a["e"]), {
            "ts": _iso(a.get("ts"), now), "t": "adim", "h": host, "o": o, "r": r, "k": kaynak, "p": a["p"],
            "m": a["m"], "e": a["e"], "n": 0, "tur": int(r == "kok"), "tok": [0] * 5, "hata": 0, "kota_hata": 0})
        g["n"] += 1
        g["tok"] = [x + int(y or 0) for x, y in zip(g["tok"], a.get("tok") or [0] * 5)]
        g["hata"] += a.get("hata") == "diger"
        g["kota_hata"] += a.get("hata") == "kota"
    satirlar = list(gruplar.values()) + satirlar
    son_kota = st.setdefault("istat_kota", {})
    tepe: dict[tuple, tuple] = {}
    for a in adimlar:
        for pen, y, s in a.get("kota") or ():
            k = (a["p"], pen)
            if k not in tepe or y >= tepe[k][0]:
                tepe[k] = (round(float(y), 3), s)
    for (p, pen), (y, s) in tepe.items():
        anahtar = f"{p}|{pen}"
        if son_kota.get(anahtar) != [y, s]:
            son_kota[anahtar] = [y, s]
            satirlar.append({"ts": now, "t": "kota", "h": host, "p": p, "pen": pen, "y": y, "s": s})
    for s in satirlar:
        audit._append_line(yol, s)
    return True


def kota_yaz(root: Path, now: str, host: str, havuz_: str, pencere: str, y: float, s) -> None:
    """Taramanın (`model_tara`) okuduğu kota penceresini günlüğe ekler; agy kotası yalnız buradan gelir."""
    audit._append_line(Path(root) / "log" / DOSYA, {"ts": now, "t": "kota", "h": host, "p": havuz_, "pen": pencere,
                                                    "y": y, "s": s})


def _gecisler(adimlar: list[dict], st: dict, host: str, o: str, now: str) -> list[dict]:
    """Kök oturumda ardışık adımlar arasında model/efor değişimi ve kanıta dayalı nedeni."""
    out = []
    son = st.get("istat_son")
    kota = dict(st.get("istat_kota") or {})  # adım adım güncellenir: aynı turda geçişten önce görülen kota sayılır
    for a in adimlar:
        onceki_kota = dict(kota)
        for pen, y, s in a.get("kota") or ():  # bu adımın kotası SONRAKİ geçişler içindir
            kota[f"{a['p']}|{pen}"] = [y, s]
        if a.get("alt") or a.get("sik") or a.get("yalniz") or a["m"] == "?":
            continue
        simdi = [a["p"], a["m"], a["e"]]
        if son and son[:3] != simdi:
            if son[:2] == simdi[:2]:
                neden = "efor"
            elif son[3] == "kota":
                neden = "kota"
            elif any(k.startswith(f"{son[0]}|") and isinstance(v, list) and v[0] >= 0.95
                     and (not v[1] or not a.get("ts") or v[1] * 1000 > a["ts"]) for k, v in onceki_kota.items()):
                neden = "kota-olasi"
            elif son[3] == "diger":
                neden = "hata"
            elif a.get("elle"):
                neden = "elle"
            else:
                neden = "bilinmiyor"
            out.append({"ts": _iso(a.get("ts"), now), "t": "gecis", "h": host, "o": o, "p0": son[0], "m0": son[1],
                        "e0": son[2], "p1": a["p"], "m1": a["m"], "e1": a["e"], "neden": neden})
        son = simdi + [a.get("hata")]
    if son:
        st["istat_son"] = son
    return out


# --------------------------------------------------------------------------- özet

def oku(root: Path) -> list[dict]:
    p = Path(root) / "log" / DOSYA
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("ts"), str):
            out.append(d)
    return out


def _donem(ts: str, donem: str) -> str:
    if donem == "ay":
        return ts[:7]
    if donem == "gun":
        return ts[:10]
    try:
        y, w, _ = datetime.fromisoformat(ts[:10]).isocalendar()
        return f"{y}-H{w:02d}"
    except ValueError:
        return "?"


def ozet(root: Path, gun: int | None = 30, donem: str = "hafta", now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    sinir = (now - timedelta(days=gun)).strftime("%Y-%m-%dT%H:%M:%SZ") if gun else ""
    R = [r for r in oku(root) if r["ts"] >= sinir]
    A = [r for r in R if r.get("t") == "adim"]
    out: dict = {"donem": {"gun": gun, "baslangic": min((r["ts"] for r in R), default=None),
                           "bitis": max((r["ts"] for r in R), default=None)}}
    adim = sum(r.get("n", 0) for r in A)
    bilinen = sum(r.get("n", 0) for r in A if r.get("e"))
    kaynak: Counter = Counter()
    for r in A:
        kaynak[r.get("k") or "?"] += r.get("n", 0)
    out["kapsam"] = {"host": dict(Counter(r.get("h") for r in A)), "adim": adim, "kaynak": dict(kaynak),
                     "efor_bilinen": bilinen, "efor_bilinmiyor": adim - bilinen,
                     "atlanan_tur": dict(Counter(r.get("neden") for r in R if r.get("t") == "atla"))}
    g: dict[tuple, dict] = defaultdict(lambda: {"oturum": set(), "tur": 0, "adim_kok": 0, "adim_alt": 0,
                                                "adim_sik": 0, "tok": [0] * 5, "hata": 0, "kota_hata": 0})
    for r in A:
        x = g[(r.get("p"), r.get("m"), r.get("e"))]
        x["oturum"].add(r.get("o"))
        x["tur"] += r.get("tur", 0)
        x[f"adim_{r.get('r', 'kok')}"] = x.get(f"adim_{r.get('r', 'kok')}", 0) + r.get("n", 0)
        x["tok"] = [a + int(b or 0) for a, b in zip(x["tok"], r.get("tok") or [0] * 5)]
        x["hata"] += r.get("hata", 0)
        x["kota_hata"] += r.get("kota_hata", 0)
    out["model"] = sorted(({"havuz": k[0], "model": k[1], "efor": k[2], **{**v, "oturum": len(v["oturum"])}}
                           for k, v in g.items()), key=lambda x: -(x["adim_kok"] + x["adim_alt"] + x["adim_sik"]))
    dg: dict[str, Counter] = defaultdict(Counter)
    for r in A:
        dg[_donem(r["ts"], donem)][r.get("p")] += r.get("n", 0)
    out["donemler"] = {k: dict(v) for k, v in sorted(dg.items())}
    kt: dict[tuple, dict] = {}
    for r in R:
        if r.get("t") != "kota":
            continue
        k = (r.get("p"), r.get("pen"))
        x = kt.setdefault(k, {"havuz": k[0], "pencere": k[1], "son": None, "son_ts": "", "sifirlama": None,
                              "azami": 0.0, "pencereler": {}})
        if r["ts"] >= x["son_ts"]:
            x.update(son=r.get("y"), son_ts=r["ts"], sifirlama=r.get("s"))
        x["azami"] = max(x["azami"], r.get("y") or 0)
        pw = x["pencereler"]
        pw[r.get("s")] = max(pw.get(r.get("s"), 0), r.get("y") or 0)
    red = Counter((r.get("p"), r.get("pen") or "?") for r in R if r.get("t") == "red")
    out["kota"] = [{**{k: v for k, v in x.items() if k != "pencereler"}, "gozlenen_pencere": len(x["pencereler"]),
                    "yuzde80_ustu_pencere": sum(v >= 0.8 for v in x["pencereler"].values())}
                   for x in sorted(kt.values(), key=lambda x: (x["havuz"], x["pencere"]))]
    out["red"] = [{"havuz": p, "pencere": pen, "adet": n} for (p, pen), n in sorted(red.items(), key=str)]
    G = [r for r in R if r.get("t") == "gecis"]
    out["gecis"] = {"neden": dict(Counter(r.get("neden") for r in G).most_common()),
                    "en_sik": [{"eski": k[0], "yeni": k[1], "neden": k[2], "adet": n} for k, n in Counter(
                        (f"{r.get('p0')}/{r.get('m0')}", f"{r.get('p1')}/{r.get('m1')}", r.get("neden"))
                        for r in G if (r.get("p0"), r.get("m0")) != (r.get("p1"), r.get("m1"))).most_common(8)]}
    return out


def _M(x: int) -> str:
    return f"{x / 1e6:.2f}M" if x >= 1e5 else f"{x / 1e3:.1f}K"


def metin(d: dict, now: datetime | None = None) -> str:
    k = d["kapsam"]
    if not k["adim"] and not d["kota"]:
        return ("bellek istatistik: bu dönemde kayıt yok. Kayıt tur sonunda başlar (Claude Code, Codex, OpenCode 2); "
                "agy ve Hermes kapsam dışı.")
    dn = d["donem"]
    y = [f"Dönem: {(dn['baslangic'] or '?')[:10]} – {(dn['bitis'] or '?')[:10]}"
         + (f" (son {dn['gun']} gün)" if dn["gun"] else " (tümü)"),
         f"Kapsam: {k['adim']} adım · host {k['host']} · efor bilinen %{100 * k['efor_bilinen'] / max(k['adim'], 1):.0f}"
         + (f" · atlanan tur {k['atlanan_tur']}" if k["atlanan_tur"] else ""), "",
         "Model ve efor (efor `?` = kayıtta yok)",
         f"  {'havuz':<16}{'model':<28}{'efor':<8}{'oturum':>7}{'tur':>6}{'adım':>7}{'alt':>6}{'girdi':>9}"
         f"{'önb.okuma':>11}{'çıktı':>9}{'kota-h':>7}"]
    for r in d["model"][:25]:
        t = r["tok"]
        y.append(f"  {str(r['havuz'])[:15]:<16}{str(r['model'])[:27]:<28}{r['efor'] or '?':<8}{r['oturum']:>7}"
                 f"{r['tur']:>6}{r['adim_kok']:>7}{r['adim_alt']:>6}{_M(t[0]):>9}{_M(t[3]):>11}{_M(t[1] + t[2]):>9}"
                 f"{r['kota_hata']:>7}")
    if len(d["model"]) > 25:
        y.append(f"  … {len(d['model']) - 25} satır daha (--json)")
    y += ["", "Dönemlere göre adım (havuz)"]
    for p, v in d["donemler"].items():
        y.append(f"  {p}: " + ", ".join(f"{h} {n}" for h, n in sorted(v.items(), key=lambda x: -x[1])))
    y += ["", "Kota (hostun bildirdiği kullanım; sağlayıcı bildirmiyorsa yalnız ret sayılır)"]
    simdi = (now or datetime.now(timezone.utc)).timestamp()
    for r in d["kota"]:
        sf = r["sifirlama"] if isinstance(r["sifirlama"], (int, float)) else None
        s = datetime.fromtimestamp(sf, timezone.utc).strftime("%m-%d %H:%M") + " UTC" if sf else "?"
        if sf and sf < simdi:
            s += ", pencere kapandı"
        y.append(f"  {r['havuz']} {r['pencere']}: son %{100 * (r['son'] or 0):.0f} (sıfırlama {s}) · azami "
                 f"%{100 * r['azami']:.0f} · ≥%80 pencere {r['yuzde80_ustu_pencere']}/{r['gozlenen_pencere']}")
    for r in d["red"]:
        y.append(f"  ret: {r['havuz']} {r['pencere']} × {r['adet']}")
    if not d["kota"] and not d["red"]:
        y.append("  kayıt yok")
    g = d["gecis"]
    y += ["", "Model değişimleri (neden: kota = aynı oturumda limit hatası, kota-olasi = ≥%95, elle = açık seçim "
              "olayı, bilinmiyor = kanıt yok)", f"  {g['neden'] or 'yok'}"]
    for r in g["en_sik"]:
        y.append(f"  {r['eski']} → {r['yeni']} ({r['neden']}) × {r['adet']}")
    return "\n".join(y)
