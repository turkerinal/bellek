"""GitHub kurulumu (S-61): private depo + ilk gönderim + otomatik senkron onayı.

Akış (tek yerden, hem insan terminalinden hem ajan oturumundaki onaydan çağrılır):
1. Kimlik (`github.auth`): `gh` yeğlenir, yoksa `GITHUB_TOKEN`/`GH_TOKEN`.
2. Depo zaten varsa: private mı (public ise RET), dolu mu, bu cihazla ORTAK GEÇMİŞ var mı? Dolu ve ilgisizse
   RET: ikinci cihaz klonlamalı (`bellek github baglan`), var olan depoya yabancı geçmiş itilmez.
3. Depo yoksa PRIVATE kurulur; sonra private olduğu API'den DOĞRULANIR (doğrulanamazsa RET).
4. `senkron.set_remote(origin)` → `gizlilik.push_check` (sır varsa RET) → `senkron.run(push=True)`
   (gizlilik kapısı orada da çalışır) → `senkron.otomatik_yaz(True)` → motor commit'i.

Bu modül onay İSTEMEZ: onay CLI'da (`bellek github kur`) ya da `onay` ayrık sürecinde alınır.
Ağ yazımı yalnız bu akıştadır; ajanın kabuğu `gh repo create`/`git push`çağıramaz (shellgate).
"""

from __future__ import annotations

from pathlib import Path

from . import github, gizlilik, senkron, vcs

VARSAYILAN_DEPO = "bellek-vault"


class KurError(RuntimeError):
    """Kurulum reddedildi: ileti kullanıcıya olduğu gibi gösterilir (sır içermez)."""


def ikinci_cihaz(sahip: str, depo: str, hedef: str = "~/bellek-vault") -> str:
    return (f"uzak depo dolu ve bu vault'la ortak geçmişi yok. Var olan depoya yabancı geçmiş itilmez.\n"
            f"Bu cihazı önce KLONLA:\n"
            f"  ./bellek github baglan {sahip}/{depo} {hedef}\n"
            f"  cd {hedef} && ./bellek setup\n"
            f"Klonlanan vault'ta `policy.json` otomatik senkronu zaten taşır: `bellek setup` onu etkinleştirir.")


def _ortak_gecmis(root: Path, url: str, branch: str) -> bool | None:
    """Uzak dalla ortak ata var mı? Dal yoksa None (ilk gönderim), ağ hatasında KurError."""
    try:
        # Yeni açılmış BOŞ depoda ref yoktur; argümansız `fetch` HEAD'i arar ve "couldn't find remote ref
        # HEAD" ile düşerdi (canlı kurulumda görüldü). Önce ref listesi: boşsa ilk gönderimdir.
        ls = vcs._git(root, "ls-remote", url, timeout=senkron.NETWORK_TIMEOUT, net=True)
        if ls.returncode == 0 and not (ls.stdout or "").strip():
            return None
        # Karşılaştırma GÖNDERİLECEK dalla yapılır: uzağın varsayılan dalı (HEAD) başka bir dal olabilir ya da
        # var olmayan bir dalı gösterebilir. Dal uzakta varsa o çekilir; yoksa HEAD; ikisi de yoksa ortak
        # geçmiş bilinemez ve dolu depoya yabancı geçmiş itilmez (False).
        refs = {ln.split("\t", 1)[1].strip() for ln in (ls.stdout or "").splitlines() if "\t" in ln}
        if ls.returncode != 0:
            hedef = None
        elif f"refs/heads/{branch}" in refs:
            hedef = f"refs/heads/{branch}"
        elif "HEAD" in refs:
            hedef = "HEAD"
        else:
            return False
        argv = ["fetch", "--no-tags", url] + ([hedef] if hedef else [])
        r = vcs._git(root, *argv, timeout=senkron.NETWORK_TIMEOUT, net=True)
    except Exception as e:  # noqa: BLE001 — ön kontrol: ağ arızasını RET'e çevir (sessiz devam yok)
        raise KurError(f"uzak depo okunamadı: {type(e).__name__} — senkron çalıştırılamaz") from None
    if r.returncode != 0:
        raise KurError(f"uzak depo okunamadı: {' '.join((r.stderr or r.stdout).split())[:200]}")
    tip = senkron._rev(root, "FETCH_HEAD")
    head = senkron._head(root)
    if not tip:
        return None
    if not head:
        return False
    return senkron.merge_base(root, head, tip) is not None


def kur(root: Path, now: str, *, sahip: str | None = None, depo: str = VARSAYILAN_DEPO,
        aciklama: str = "", remote: str = "origin", ilk_push: bool = True) -> dict:
    """Private depoyu kurar/doğrular, ilk gönderimi yapar ve otomatik senkronu açar."""
    root = Path(root)
    if not vcs.available():
        raise KurError("git kurulu değil")
    if not vcs.is_repo(root):
        raise KurError("vault bir git deposu değil (önce `bellek setup` ya da `bellek git init`)")
    a = github.auth()
    if not a.get("ok"):
        raise KurError("GitHub kimliği yok: `gh auth login` ya da ortamda GITHUB_TOKEN/GH_TOKEN "
                       "(gh kurulu değilse: https://cli.github.com)")
    sahip = (sahip or a.get("kullanici") or "").strip()
    if not sahip:
        raise KurError("depo sahibi belirlenemedi: `--sahip <kullanici>` ver")
    depo = (depo or VARSAYILAN_DEPO).strip()
    sahip, depo = github.split_slug(f"{sahip}/{depo}")
    slug = f"{sahip}/{depo}"
    adimlar: list[str] = []
    # Komuttan ÖNCE şüpheli görünen korumalı yollar: bu komutun yazdığı policy.json bunlara katılırsa
    # aklanmaz (kurcalama uyarısı sürer).
    pre = vcs.guarded_paths(root) if vcs.is_repo(root) else []

    st = github.repo_state(sahip, depo)
    if st["durum"] == "bilinmiyor":
        raise KurError(f"{slug} durumu öğrenilemedi (ağ/kimlik); kurulum başlamadı")
    if st["durum"] == "var" and st.get("private") is False:
        raise KurError(f"{slug} PUBLIC: notlar ve günlükler oraya gönderilmez. Önce depoyu private yap "
                       "(GitHub → Settings → Danger Zone) ya da başka ad kullan")
    if st["durum"] == "yok":
        github.create_private_repo(sahip, depo, aciklama or f"bellek vault ({root.name})")
        adimlar.append(f"private depo kuruldu: {slug}")
        st = github.repo_state(sahip, depo)
        if st["durum"] != "var":
            raise KurError(f"{slug} kuruldu ama doğrulanamadı (ağ?); kurulum durdu")
    if st.get("private") is not True:
        raise KurError(f"{slug} private olduğu DOĞRULANAMADI (public ya da bilinmiyor); gönderim yapılmadı")
    adimlar.append(f"private doğrulandı: {slug}")

    url = github.clone_url(sahip, depo)
    branch = senkron._branch(root) or "main"
    if st.get("dolu"):
        if _ortak_gecmis(root, url, branch) is False:
            raise KurError(ikinci_cihaz(sahip, depo))
        adimlar.append("uzak depo bu vault'la ortak geçmişte")

    senkron.set_remote(root, url, remote)
    adimlar.append(f"uzak yazıldı: {remote} → {url}")
    gz = gizlilik.push_check(root)
    if not gz.get("ok"):
        raise KurError("gizlilik taraması temiz değil: " + _gz_text(gz))
    adimlar.append(f"gizlilik taraması temiz ({gz.get('scanned', {}).get('blobs', 0)} blob)")
    # Onay, İLK GÖNDERİMDEN ÖNCE yazılır ve commit edilir: depoyu klonlayan cihaz onayı da alır (S-61).
    senkron.otomatik_yaz(root, True, remote)
    vcs.commit(root, now, "bellek: GitHub kurulumu (private depo + otomatik senkron)",
               trusted=vcs.trust_except((vcs.POLICY_FILE,), pre))
    adimlar.append("otomatik senkron açık (policy.json)")
    if ilk_push:
        res = senkron.run(root, now, push=True, remote=remote)
        if not res.get("ok") or not res.get("push"):
            raise KurError("ilk gönderim başarısız: " + (res.get("push_hata") or
                                                        res.get("push_engellendi") or "bilinmeyen hata"))
        adimlar.append("ilk gönderim tamam")
    return {"ok": True, "depo": slug, "url": url, "remote": remote, "adimlar": adimlar,
            "otomatik": True, "ikinci_cihaz": ikinci_cihaz(sahip, depo)}


def _gz_text(gz: dict) -> str:
    s = gz.get("secrets") or []
    if s:
        return "; ".join(f"{x['path']}:{x.get('line') or '-'} ({x['pattern']})" for x in s[:10])
    if (gz.get("scanned") or {}).get("truncated"):
        onarim = gizlilik.onarim(gz)
        return (f"tarama kısmi kaldı ({gizlilik.kismi_neden(gz)}) — {onarim}" if onarim else
                "tarama kısmi kaldı (boyut tavanı) — `bellek gizlilik`")
    return "gizlilik taraması tamamlanamadı — `bellek gizlilik`"


def onay_metni(sahip: str, depo: str, *, otomatik: bool = True) -> str:
    """Onay sorusunun metni: NE gönderilecek, depo PRIVATE mı, otomatik senkron açılacak mı."""
    tail = ("\n\nOtomatik senkron AÇILACAK: bundan sonra her oturum başında/sonunda vault bu depoya\n"
            "kendiliğinden eşitlenir (gönderim dahil). Bu ayar policy.json'dadır ve depoyla birlikte\n"
            "öteki cihazlara gider; kapatmak için `bellek sync otomatik --kapat`."
            if otomatik else "")
    return (f"bellek, hafıza vault'unu GitHub'a yedeklemek istiyor:\n\n"
            f"Depo: {sahip}/{depo}\n"
            f"Görünürlük: PRIVATE (zorunlu; private olduğu kurulumda GitHub'dan doğrulanır)\n"
            f"Yüklenecek: notlar (notes/), projeler, skill'ler, oturum günlükleri (log/) ve vault\n"
            f"yapılandırması. Bunlar uzak depoya gider; depo private olsa da GitHub hesabına bağlıdır.\n"
            f"Yerelde kalanlar: indeks (.index/), kilitler, oturum durumu, serve-token.\n"
            f"Depo zaten doluysa ve bu cihazla ortak geçmişi yoksa kurulum reddedilir (klonla)."
            f"{tail}\n\nOnaylıyor musunuz?")
