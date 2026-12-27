"""Kabuk sınıfları (S-144, S-166): sır sızdırma, geri dönüşsüz silme, dışarı gönderim ve ödeme.

Her kabuk komutunda değerlendirilir. Eşleşme reddedilir (eksenli sınıfta politika ekseni RET derse); ajan aynı komutu
`bellek iste` ile düzeyine göre tek dokunuş ya da PIN'le yaptırabilir (`duzey`). Onaysız düzeydeki silme (geçici dizin,
yeniden üretilebilir çıktı, git'in geri getirdiği yol, projenin `tmp/`u) bulgu sayılmaz.

S-166: eski gölge kip (`shadow | enforce | off`, `policy.json` `kabuk_siniflari`, `would_block` sayacı,
`bellek gate --golge`) kaldırıldı: dört sınıf da ölçülüp zorunlu kipe geçmişti; kip makinesi yalnız yüktü.
Bu modül YAPMAZ: politika yazmaz, komut çalıştırmaz.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from . import audit, gate, secretscan, shellgate

KOMUT_MAX = 160

# Sınıf → açıklama, dedektör ve (varsa) politika ekseni. Eksenli sınıfın eşleşmesi politikanın o eksenine CANLI sorulur
# (`gate.decide`); eksen kuralı `policy.json` ile gevşetilemez (`gate.effective_policy`).
SINIFLAR = {
    # S-161: yalnız sayan `sir_okuma` sınıfı kaldırıldı (okuma serbest, S-144); sır gönderme `sir_sizdirma`.
    "sir_sizdirma": {"aciklama": "sır dosyasını dışarı gönderme",
                     "dedektor": lambda script, cwd, root=None: [
                         {**b, "sinif": "sir_sizdirma"} for b in shellgate.secret_access(script, cwd)
                         if b["neden"] == "sizdirma"] + _onay_anahtari(script)},
    "yikici_silme": {"eksen": "destructive",
                     "aciklama": "vault dışında geri dönüşsüz silme (rm, shred, find -delete, aygıt yazma, DROP TABLE)",
                     "dedektor": lambda script, cwd, root=None: _silmeler(script, cwd, root)},
    "disari_gonderim": {"eksen": "external_comm",
                        "aciklama": "vault içeriğinin ağa gönderimi (curl @dosya/-T/boru, scp, rsync host:, nc) ve paket yayını (npm publish)",
                        "dedektor": lambda script, cwd, root=None: shellgate.effects(script, cwd, root)},
    "odeme": {"eksen": "payment",
              "aciklama": "ödeme / hesap harcaması (stripe create, cast send, aws purchase-*, ödeme API'sine yazma)",
              "dedektor": lambda script, cwd, root=None: shellgate.effects(script, cwd, root)},
}
NEDEN_GUCU = {"onay_anahtari": 4, "okuma": 1, "kopyalama": 2, "sizdirma": 3, "cozulemeyen_hedef": 1, "cihaz_yazma": 2,
              "geri_donussuz_silme": 3, "uzak_silme": 3, "veritabani_silme": 3, "dosya_silme": 2, "paket_yayini": 2, "vault_icerigi": 3}


_ONAY_ANAHTARI = re.compile(r"(?:uydu-onay|kutu-anahtar)/+(?:id_ed25519(?!\.pub)|[^\s/]*[*?\[{])")


# S-200: bu cihazın kime iş izni verdiğini tutan dosyalar. Okunur; kabuktan yazmak izni insansız açmak olurdu.
_YETKI_DOSYASI = r"(?:\.config/+bellek/+(?:kutu|isler|kutu-yetki|esle-nonce)\.json|\.ssh/+authorized_keys)"
_YETKI_YAZMA = re.compile(
    rf">\s*[\"']?[^\s;|&<>]*{_YETKI_DOSYASI}|\b(?:tee|cp|mv|install|ln|rsync|scp|dd|truncate|patch|ssh-copy-id)\b[^;|&\n]*{_YETKI_DOSYASI}"
    rf"|\b(?:sed|perl)\b[^;|&\n]*\s-\w*i[^;|&\n]*{_YETKI_DOSYASI}|\b(?:python|perl|node|ruby)[\d.]*\b(?=.*(?:write|dump\(|replace|rename|copy|unlink|[\"'][wax]b?\+?[\"'])).*{_YETKI_DOSYASI}"
    r"|-Y\s*sign\b.*bellek-uydu-yetki|bellek-uydu-yetki.*-Y\s*sign\b", re.S)


def _onay_anahtari(script: str) -> list[dict]:
    """S-197: uydu onaylarını imzalayan anahtar. Okumak da imza attırmak da ajanın kendi onayını üretmesidir; anahtarı
    yalnız `uyduonay` kullanıcının yanıtından sonra kullanır. Sezgidir: dolaylı yazımı yakalamaz (OC-9)."""
    return [{"sinif": "sir_sizdirma", "neden": "onay_anahtari", "yol": "~/.config/bellek/uydu-onay/id_ed25519"}] \
        if _ONAY_ANAHTARI.search(script or "") or _YETKI_YAZMA.search(script or "") else []


def _silmeler(script: str, cwd: str, root: Path | None) -> list[dict]:
    """Onaysız düzeydeki silme bulgu değildir."""
    from . import duzey
    return [b for b in shellgate.effects(script, cwd, root)
            if b["sinif"] != "yikici_silme" or duzey.silme_duzeyi(b.get("tam") or b["yol"], b["neden"], root) != duzey.ONAYSIZ]


def evaluate(script: str, cwd: str, root: Path | None = None) -> list[dict]:
    """Her sınıf için EN GÜÇLÜ bulgu: `{"sinif", "neden", "yol", "yollar"}`. Dedektör istisnası yükselir
    (çağıran fail-open sayar)."""
    out = []
    for sinif, tanim in SINIFLAR.items():
        bul = [b for b in tanim["dedektor"](script, cwd, root) if b.get("sinif") == sinif]
        if not bul:
            continue
        en = max(bul, key=lambda b: NEDEN_GUCU.get(b["neden"], 0))
        out.append({"sinif": sinif, "neden": en["neden"], "yol": en["yol"],
                    "yollar": list(dict.fromkeys(b["yol"] for b in bul))[:5]})
    return out


_GIZLI_SECENEK = re.compile(
    r"""(?P<o>(?:^|\s)(?:-u|--user|-H|--header|--oauth2-bearer|--password|--pass|--token|--api-key|-p)(?:\s+|=))"""
    r"""(?P<v>'[^']*'|"[^"]*"|\S+)""")
_UZUN = re.compile(r"[A-Za-z0-9_+=\-]{32,}")


def command_hash(script: str) -> str:
    return hashlib.sha256((script or "").encode("utf-8", "replace")).hexdigest()


def redact_command(script: str, max_len: int = KOMUT_MAX) -> str:
    """Günlüğe yazılacak komut: ilk satır, ev dizini `~`, kimlik seçeneği değerleri ve uzun belirteçler maskeli,
    `secretscan` maskesi, kontrol karakterleri ayıklanmış, en çok `max_len` karakter."""
    s = script or ""
    lines = [x for x in re.split(r"[\r\n\x85  ]", s) if x.strip()]
    s = (lines[0] + (" …" if len(lines) > 1 else "")) if lines else ""
    home = os.path.expanduser("~")
    if home and home not in ("/", "~"):
        s = s.replace(home, "~")
    s = _GIZLI_SECENEK.sub(lambda m: m.group("o") + "[GIZLI]", s)
    s = _UZUN.sub("[UZUN]", s)
    s = secretscan.redact(s, level="tam", replacement="[GIZLI]")
    s = gate.safe_log_path(s, max_len=0)
    if len(s) > max_len:
        s = s[:max_len - 1] + "…"
    return s


def kaydet_red(root: Path, now: str, bulgu: dict, script: str, session: str, dec=None) -> None:
    """Reddedilen eşleşmeyi sayar ve günlüğe yazar (`gate_blocked`, `op: gate`). Sır değeri yazılmaz."""
    sinif, neden = bulgu["sinif"], bulgu["neden"]
    row = {"turn_id": f"{session}-{now}", "op": "gate", "id": f"kabuk:{sinif}",
           "path": gate.safe_log_path(bulgu.get("yol") or "-"), "content_hash": "-",
           "policy_sha256": gate.policy_sha256(root), "sinif": sinif, "neden": neden, "permit": False,
           "reason": f"kabuk:{sinif}:{neden}", "komut_sha256": command_hash(script), "komut": redact_command(script),
           "session": session}
    if dec is not None:
        row.update({"eksen": dec.axis, "eksen_neden": dec.reason, "policy_sha256": dec.policy_sha256})
    audit.count(root, now, "gate_blocked", reason=f"kabuk:{sinif}", via="shell")
    audit.log_event(root, now, row)


def eksen_karari(root: Path, sinif: str, neden: str = ""):
    """Sınıfın politika ekseni varsa ona CANLI sorar (`gate.decide`); eksensiz sınıf için None."""
    eksen = SINIFLAR.get(sinif, {}).get("eksen")
    if not eksen:
        return None
    return gate.decide(Path(root), eksen, {"effect": sinif, "reason": neden})


def zorla(root: Path, bulgu: dict) -> bool:
    """Bulgu reddedilir mi? Eksensiz sınıf (sir_sizdirma) her zaman; eksenli sınıf eksen kararı RET ise."""
    dec = eksen_karari(root, bulgu["sinif"], bulgu.get("neden", ""))
    return dec is None or not dec.permit


def deny_text(bulgu: dict) -> str:
    """RET metni: sınıf, neden ve yol ADI; içerik asla."""
    if not bulgu["sinif"].startswith("sir_"):
        aciklama = SINIFLAR.get(bulgu["sinif"], {}).get("aciklama", bulgu["sinif"])
        return (f"bellek gate: blocked (kabuk:{bulgu['sinif']}). Komut politikanın "
                f"{SINIFLAR.get(bulgu['sinif'], {}).get('eksen', '?')} eksenine takılıyor ({aciklama}): "
                f"{gate.safe_log_path(bulgu.get('yol') or '-', max_len=120)}. Bunu kendin yapma: komutu yanıtta "
                "bir bash bloğuyla kullanıcıya bırak ve turu bitir.")
    ne = {"okuma": "içeriğini okuyor", "kopyalama": "kopyalıyor", "sizdirma": "dışarı gönderiyor",
          "onay_anahtari": "(uydu onaylarını imzalayan anahtar) kendisini kullanıyor"}.get(
        bulgu["neden"], bulgu["neden"])
    return (f"bellek gate: blocked (kabuk:{bulgu['sinif']}). Komut bir sır dosyasının {ne}: "
            f"{gate.safe_log_path(bulgu.get('yol') or '-', max_len=120)}. Sırrı okumadan çalış (varlığını `ls`/`test -f` "
            "ile denetle, anahtarı `ssh -i` ile kullan); gerçekten gerekiyorsa komutu kullanıcıya bırak.")
