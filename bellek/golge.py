"""Gölge kip (would_block): yeni kabuk kural sınıfları önce ÖLÇÜLÜR, sonra zorlanır (INCELEME 2026-12-01 §1.3).

S-144: `sir_sizdirma`, `yikici_silme`, `disari_gonderim`, `odeme` varsayılanı `enforce`: bir hafta ölçüldü; ret artık çıkmaz değil,
`bellek iste` ile tek dokunuş ya da PIN'dir ve onaysız düzeydeki silme bulgu sayılmaz (`duzey.silme_duzeyi`).

Her sınıfın kipi `shadow | enforce | off`:
- `shadow` (yeni sınıf böyle başlar): her komutta değerlendirilir, ASLA reddetmez; eşleşme `would_block` olarak
  sayılır (`log/counters.jsonl`, etiket: sınıf + kısa neden) ve günlüğe yazılır (`log/GÜN.jsonl`, `op: would_block`:
  sınıf, neden, yol etiketi, komut özeti `komut_sha256` ve maskelenmiş + kısaltılmış komut). Sır değeri yazılmaz.
- `enforce`: aynı eşleşme kapı reddidir (`gate_blocked`, `op: gate`, `permit: false`).
- `off`: değerlendirilmez.

Kip `policy.json` içindeki `"kabuk_siniflari": {"<sınıf>": "<kip>"}` ile seçilir. `policy.json` korumalıdır: ajan kipi
değiştiremez, kullanıcı değiştirir. Bilinmeyen sınıf ve geçersiz kip yok sayılır (varsayılan kalır); okunamayan
politika da varsayılandır (gölge sınıf reddetmediği için fail-open burada bir şeyi gevşetmez). Bir hafta sonra
`bellek gate --golge` sınıf başına sayıları ve son örnekleri gösterir; kullanıcı `enforce`'a geçip geçmeyeceğine karar verir.

Mevcut zorlanan kapılar (yazma kapısı, köprü kapısı, sudo, öneri kararı) bu tablonun DIŞINDADIR ve değişmez.
Bu modül YAPMAZ: politika yazmaz, komut çalıştırmaz.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import audit, gate, secretscan, shellgate

KIPLER = ("shadow", "enforce", "off")
POLICY_KEY = "kabuk_siniflari"
KOMUT_MAX = 160
ORNEK_MAX = 5

# Sınıf → (varsayılan kip, açıklama, dedektör). Yeni sınıf GÖLGEDE başlar.
# G-02: `eksen` taşıyan sınıfların eşleşmesi politikanın o eksenine CANLI sorulur (`gate.decide`): karar günlükte
# (`eksen`, `eksen_karar`, `eksen_neden`, `policy_sha256`) durur; `enforce` kipinde eksen RET ise komut reddedilir.
# Eksen kuralı `policy.json` ile gevşetilemez (`gate.effective_policy`), kip tablosu ise politikanın parçasıdır:
# değişirse `policy_sha256` değişir.
SINIFLAR = {
    "sir_okuma": {"varsayilan": "shadow",  # okuma serbesttir (S-144), yalnız sayılır; gönderme `sir_sizdirma`
                  "aciklama": "sır dosyası okuma / kopyalama / dışarı gönderme (~/.ssh, .env, *.pem, kimlik dosyaları)",
                  "dedektor": lambda script, cwd, root=None: shellgate.secret_access(script, cwd)},
    "sir_sizdirma": {"varsayilan": "enforce", "aciklama": "sır dosyasını dışarı gönderme",
                     "dedektor": lambda script, cwd, root=None: [
                         {**b, "sinif": "sir_sizdirma"} for b in shellgate.secret_access(script, cwd)
                         if b["neden"] == "sizdirma"]},
    "yikici_silme": {"varsayilan": "enforce", "eksen": "destructive",
                     "aciklama": "vault dışında geri dönüşsüz silme (rm, shred, find -delete, aygıt yazma, DROP TABLE)",
                     "dedektor": lambda script, cwd, root=None: _silmeler(script, cwd, root)},
    "disari_gonderim": {"varsayilan": "enforce", "eksen": "external_comm",
                        "aciklama": "vault içeriğinin ağa gönderimi (curl @dosya/-T/boru, scp, rsync host:, nc) ve paket yayını (npm publish)",
                        "dedektor": lambda script, cwd, root=None: shellgate.effects(script, cwd, root)},
    "odeme": {"varsayilan": "enforce", "eksen": "payment",
              "aciklama": "ödeme / hesap harcaması (stripe create, cast send, aws purchase-*, ödeme API'sine yazma)",
              "dedektor": lambda script, cwd, root=None: shellgate.effects(script, cwd, root)},
}
NEDEN_GUCU = {"okuma": 1, "kopyalama": 2, "sizdirma": 3, "cozulemeyen_hedef": 1, "cihaz_yazma": 2,
              "geri_donussuz_silme": 3, "uzak_silme": 3, "veritabani_silme": 3, "dosya_silme": 2, "paket_yayini": 2, "vault_icerigi": 3}


def _silmeler(script: str, cwd: str, root: Path | None) -> list[dict]:
    """Onaysız düzeydeki silme (geçici dizin, yeniden üretilebilir çıktı, git'in geri getirdiği yol) bulgu değildir."""
    from . import duzey
    return [b for b in shellgate.effects(script, cwd, root)
            if b["sinif"] != "yikici_silme" or duzey.silme_duzeyi(b.get("tam") or b["yol"], b["neden"], root) != duzey.ONAYSIZ]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def modes(root: Path) -> dict[str, str]:
    """Sınıf başına etkin kip. Politika okunamazsa / değer geçersizse varsayılan."""
    out = {k: v["varsayilan"] for k, v in SINIFLAR.items()}
    try:
        pol = json.loads((Path(root) / "policy.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    tab = pol.get(POLICY_KEY) if isinstance(pol, dict) else None
    if isinstance(tab, dict):
        for k, v in tab.items():
            if k in out and v in KIPLER:
                out[k] = v
    return out


def evaluate(script: str, cwd: str, kip: dict[str, str] | None = None, root: Path | None = None) -> list[dict]:
    """Kapalı olmayan her sınıf için EN GÜÇLÜ bulgu: `{"sinif", "neden", "yol", "yollar"}`. Dedektör istisnası yükselir
    (çağıran fail-open sayar)."""
    kip = kip or {k: v["varsayilan"] for k, v in SINIFLAR.items()}
    out = []
    for sinif, tanim in SINIFLAR.items():
        if kip.get(sinif, tanim["varsayilan"]) == "off":
            continue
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


def kaydet(root: Path, now: str, bulgu: dict, script: str, session: str, kip: str) -> None:
    """Gölge eşleşmesini sayar ve günlüğe yazar (`would_block`). Zorlanan eşleşme `gate` satırıdır."""
    sinif, neden = bulgu["sinif"], bulgu["neden"]
    yol = gate.safe_log_path(bulgu.get("yol") or "-")
    row = {"turn_id": f"{session}-{now}", "id": f"golge:{sinif}", "path": yol, "content_hash": "-",
           "policy_sha256": gate.policy_sha256(root), "sinif": sinif, "neden": neden, "kip": kip,
           "komut_sha256": command_hash(script), "komut": redact_command(script), "session": session}
    dec = eksen_karari(root, sinif, neden)
    if dec is not None:
        row.update({"eksen": dec.axis, "eksen_karar": "allow" if dec.permit else "deny", "eksen_neden": dec.reason,
                    "policy_sha256": dec.policy_sha256})
    if kip == "enforce" and (dec is None or not dec.permit):
        audit.count(root, now, "gate_blocked", reason=f"golge:{sinif}", via="shell")
        audit.log_event(root, now, {**row, "op": "gate", "permit": False, "reason": f"golge:{sinif}:{neden}"})
    else:
        audit.count(root, now, "would_block", sinif=sinif, neden=neden)
        audit.log_event(root, now, {**row, "op": "would_block"})


def eksen_karari(root: Path, sinif: str, neden: str = ""):
    """Sınıfın politika ekseni varsa ona CANLI sorar (`gate.decide`); eksensiz sınıf için None. Eksen sorusu kip
    `shadow` iken de sorulur: karar günlüğe yazılır, davranışı değiştirmez."""
    eksen = SINIFLAR.get(sinif, {}).get("eksen")
    if not eksen:
        return None
    return gate.decide(Path(root), eksen, {"effect": sinif, "reason": neden})


def zorla(root: Path, bulgu: dict) -> bool:
    """`enforce` kipinde bulgu reddedilir mi? Eksensiz sınıf (sir_okuma) her zaman; eksenli sınıf eksen kararı RET ise."""
    dec = eksen_karari(root, bulgu["sinif"], bulgu.get("neden", ""))
    return dec is None or not dec.permit


def deny_text(bulgu: dict) -> str:
    """RET metni: sınıf, neden ve yol ADI; içerik asla."""
    if not bulgu["sinif"].startswith("sir_"):
        aciklama = SINIFLAR.get(bulgu["sinif"], {}).get("aciklama", bulgu["sinif"])
        return (f"bellek gate: blocked (golge:{bulgu['sinif']}). Komut politikanın "
                f"{SINIFLAR.get(bulgu['sinif'], {}).get('eksen', '?')} eksenine takılıyor ({aciklama}): "
                f"{gate.safe_log_path(bulgu.get('yol') or '-', max_len=120)}. Bunu kendin yapma: komutu yanıtta "
                "bir bash bloğuyla kullanıcıya bırak ve turu bitir.")
    ne = {"okuma": "içeriğini okuyor", "kopyalama": "kopyalıyor", "sizdirma": "dışarı gönderiyor"}.get(
        bulgu["neden"], bulgu["neden"])
    return (f"bellek gate: blocked (golge:{bulgu['sinif']}). Komut bir sır dosyasının {ne}: "
            f"{gate.safe_log_path(bulgu.get('yol') or '-', max_len=120)}. Sırrı okumadan çalış (varlığını `ls`/`test -f` "
            "ile denetle, anahtarı `ssh -i` ile kullan); gerçekten gerekiyorsa komutu kullanıcıya bırak.")


def _parse(ts: str) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def ozet(root: Path, gun: int = 7, now: str | None = None) -> dict:
    """Son `gun` günde sınıf başına `would_block` sayısı, nedenlere dağılımı, etkin kip ve son örnekler."""
    now = now or _now()
    end = _parse(now) or datetime.now(timezone.utc)
    start = end - timedelta(days=max(0, int(gun)))
    kip = modes(root)
    sin = {k: {"kip": kip[k], "toplam": 0, "nedenler": {}, "ornekler": [], "aciklama": v["aciklama"]}
           for k, v in SINIFLAR.items()}
    for c in audit.read_counters(root):
        if c.get("name") != "would_block":
            continue
        t = _parse(c.get("ts"))
        if t is None or t < start or t > end:
            continue
        lab = c.get("labels") or {}
        s = sin.setdefault(str(lab.get("sinif")), {"kip": "?", "toplam": 0, "nedenler": {}, "ornekler": [],
                                                    "aciklama": "bilinmeyen sınıf"})
        s["toplam"] += 1
        n = str(lab.get("neden") or "-")
        s["nedenler"][n] = s["nedenler"].get(n, 0) + 1
    for r in audit.iter_log(root, since=start.strftime("%Y-%m-%d")):
        if r.get("op") != "would_block" or r.get("sinif") not in sin:
            continue
        t = _parse(r.get("ts"))
        if t is None or t < start or t > end:
            continue
        sin[r["sinif"]]["ornekler"].append({"ts": r.get("ts"), "neden": r.get("neden"), "yol": r.get("path"),
                                            "komut": r.get("komut")})
    for s in sin.values():
        s["ornekler"] = s["ornekler"][-ORNEK_MAX:]
    return {"gun": gun, "baslangic": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "bitis": now, "siniflar": sin}


def ozet_metni(rep: dict) -> str:
    lines = [f"Gölge kip özeti (son {rep['gun']} gün; {rep['baslangic'][:10]} → {rep['bitis'][:10]})"]
    for k, s in rep["siniflar"].items():
        dag = ", ".join(f"{n} {c}" for n, c in sorted(s["nedenler"].items(), key=lambda x: -x[1])) or "—"
        lines.append(f"{k} [{s['kip']}]: {s['toplam']} would_block — {dag}")
        lines.append(f"  {s['aciklama']}")
        for o in s["ornekler"]:
            lines.append(f"  {str(o.get('ts'))[:16]} {o.get('neden')} {o.get('yol')} · {o.get('komut')}")
    lines.append(f'Zorlamak için policy.json: "{POLICY_KEY}": {{"<sınıf>": "enforce"}} (kapatmak: "off"). '
                 "Karar ölçüte bağlı: örneklerin çoğu gerçek risk mi, yoksa sıradan iş mi?")
    return "\n".join(lines)
