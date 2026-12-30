"""Belgelerdeki `bellek …` komut örnekleri gerçek komut satırıyla tutmalı.

Belge ile kod ayrışırsa (bir seçenek adı değişir, bir alt komut kalkar, bir örnek eksik argüman verir) kullanıcı ya
da ajan belgedeki komutu kopyalar ve hata alır. Bu testler README, INSTALL ve docs/ altındaki her kod parçasından
`bellek` çağrılarını çıkarır, `build_parser()` ile ayrıştırır; İngilizce ve Türkçe kopyaların aynı komutları ve
seçenekleri gösterdiğini, her komutun ve eyleminin bir yerde belgelendiğini denetler. Komut çalıştırılmaz; yalnız
ayrıştırılır (yan etkisiz, ağ yok).
"""
import argparse
import contextlib
import functools
import io
import re
import shlex
import unittest
from pathlib import Path

from bellek import cli

KOK = Path(__file__).resolve().parent.parent

# Tarihli denetim/inceleme notları, karar günlüğü ve tasarım taslakları geçmişi anlatır; o günkü komutları içerir.
_TARIHSEL = re.compile(r"\d{4}-\d{2}-\d{2}|DECISIONS|RESIDUAL|ARASTIRMA")

# Komut satırının başı: `bellek`, `./bellek`, `bin/bellek`, `python3 -m bellek`.
_ONEK = re.compile(r"(?:^|[\s`(;&])(?:\./bellek|bin/bellek|python3 -m bellek|bellek)\s+([a-z][^`\n&]*)")

# Kod içinde `bellek` ile başlayan ama komut olmayan düz metin (ör. ajana verilen İngilizce ipucu).
_KOMUT_DEGIL = ("by following", "extra: an optional")

# Belgelenmemesi bilinçli olan komut ve eylemler: iç/ileri düzey araçlar ya da eşanlamlılar. Yeni bir komut ya da
# eylem eklendiğinde ya belgelenir ya da buraya gerekçesiyle eklenir.
_BELGESIZ_IZINLI = {
    "cihaz parola-hedef": "Telegram botunun iç ucu (`/cihaz sifre`); elle ve ajan oturumunda çalışmaz",
    "cihaz parola-uzak": "Telegram botunun iç ucu (`/cihaz sifre`); elle ve ajan oturumunda çalışmaz",
    "init": "setup kasayı kendisi kurar; elle kurulum için",
    "konu": "konu katmanı; ajanın kullandığı iç araç",
    "ortak": "setup/install'ın kurduğu ortak MCP/skill düzeni",
    "night": "gece turunun kendisi; zamanlayıcı çalıştırır",
    "proposals": "gece önerileri; kart ve onay kanalı yönetir",
    "proposals list": "kart ve onay kanalı yönetir; `proposals show` belgelenmiş",
    "proposals approve": "kart ve onay kanalı yönetir",
    "proposals reject": "kart ve onay kanalı yönetir",
    "proposals revive": "kart ve onay kanalı yönetir",
    "git": "setup/github kur git takibini kendisi açar; doctor `git init` önerir",
    "gate": "kapı kararı; kancaların iç aracı",
    "skill": "gece turu prosedür kayıtlarından SKILL.md üretir; elle gerekmez",
    "commit": "her yazım ve tur sonu kendiliğinden commit eder; `--onayla` doctor iletisinde anlatılır",
    "archive": "kart/ajan kimlikle kullanır; kısa kimlik notunda adı geçer",
    "restore": "archive'ın tersi",
    "unut": "çıktısı kendi kullanımını anlatır",
    "extra tamamla": "setup/update ve arka plan denetiminin iç adımı; kullanıcı `extra ac` kullanır",
    "is liste": "varsayılan eylem; `bellek is` ile belgelenmiş",
    "cihaz durum": "varsayılan eylem; `bellek cihaz` ile belgelenmiş",
    "hata liste": "varsayılan eylem; `bellek hata` ile belgelenmiş",
    "task set": "ajan kullanır; tür listesinde durumlar belgelenmiş",
    "task list": "ajan kullanır",
    "prefs normal": "`prefs ekonomik` satırında normal | ekonomik | manuel",
    "prefs manuel": "`prefs ekonomik` satırında normal | ekonomik | manuel",
    "zamanla calistir": "zamanlayıcının çağırdığı yol; elle koşu için `zamanla dene` belgelenmiş",
    "zamanla yokla": "ortak nöbetin çağırdığı yol; automation.md'de adı geçer",
    "vektor serve": "motorun başlattığı sunucu",
    "vektor kapat": "iç eylem; `vektor kaldir` belgelenmiş",
    "index status": "ileri düzey",
    "index catch-up": "kancanın iç eylemi",
    "projects add": "setup/proje kaydı ajan aracı",
    "projects list": "ajan aracı",
    "projects which": "ajan aracı",
    "yetki denetle": "pacman kancasının çağırdığı iç eylem",
    "uzak-onay uydu-dinle": "ana cihazdaki aracının SSH ile çağırdığı iç eylem",
}


@functools.lru_cache(maxsize=1)
def _ayristirici() -> argparse.ArgumentParser:
    return cli.build_parser()


def belgeler() -> list[Path]:
    out = [KOK / "README.md", KOK / "README.tr.md", KOK / "INSTALL.md", KOK / "CONTRIBUTING.md"]
    out += [p for p in sorted((KOK / "docs").glob("*.md")) if not _TARIHSEL.search(p.name)]
    return [p for p in out if p.exists()]


def kod_parcalari(metin: str):
    """(satır, metin): çitli bloklardaki satırlar (`\\` devamı birleşir) ve satır aşabilen satır içi kodlar."""
    blok, duz, bekleyen = False, [], None
    for n, line in enumerate(metin.splitlines(), 1):
        if line.lstrip().startswith("```"):
            blok = not blok
            duz.append("")
            continue
        if not blok:
            duz.append(line)
            continue
        duz.append("")
        if bekleyen:
            bekleyen = (bekleyen[0], bekleyen[1] + " " + line.strip())
        else:
            bekleyen = (n, line)
        if bekleyen[1].rstrip().endswith("\\"):
            bekleyen = (bekleyen[0], bekleyen[1].rstrip()[:-1])
            continue
        yield bekleyen
        bekleyen = None
    d = "\n".join(duz)
    for m in re.finditer(r"`([^`]+)`", d):
        yield d.count("\n", 0, m.start()) + 1, " ".join(m.group(1).split())


def ornekler():
    """(dosya, satır, komut metni) — her `bellek …` çağrısı, `|` ile ayrılmış eylem seçenekleri açılmış."""
    for f in belgeler():
        for n, parca in kod_parcalari(f.read_text(encoding="utf-8")):
            # `kur|durum` gibi seçenek listesi kabuk borusu değildir: boşluksuz `|` eylem seçeneğidir; seçenek
            # seçenekleri (`--key-env <ENV>|--key-file <YOL>`) birlikte denenir.
            parca = re.sub(r"(?<=[\w>\]])\|(?=-)", " ", parca)
            parca = re.sub(r"(?<=\w)\|(?=\w)", "\x00", parca)
            for m in _ONEK.finditer(parca.replace(" | ", "\n")):
                metin = m.group(1).strip()
                if metin.startswith(_KOMUT_DEGIL):
                    continue
                yield f, n, metin


def _altlar(ap):
    for a in ap._actions:
        if isinstance(a, argparse._SubParsersAction):
            return a.choices
    return {}


def _yorumsuz(metin: str) -> str:
    return re.split(r"\s#\s|\s{2,}#", metin)[0]


def _belirteclere(metin: str) -> list[list[str]] | None:
    metin = _yorumsuz(metin)
    metin = re.sub(r"<[^>]*>", "\x01", metin)            # yer tutucu
    metin = re.sub(r"\[([^\]]*)\]", r"\1", metin)          # isteğe bağlı kısım: varmış gibi denenir
    metin = metin.replace("…", "").replace("...", "")
    try:
        tok = shlex.split(metin)
    except ValueError:
        return None
    # Seçenek listesi (`kur\x00durum`): her seçenek ayrı bir örnek.
    for i, t in enumerate(tok):
        if "\x00" in t:
            return [v for s in t.split("\x00") for v in (_belirteclere_tek(tok[:i] + [s] + tok[i + 1:]),) if v]
    return [_belirteclere_tek(tok)]


def _belirteclere_tek(tok: list[str]) -> list[str]:
    """Yer tutucuyu, seçenekli bir argümanın yerindeyse ilk geçerli seçenekle, değilse düz bir değerle doldurur."""
    alt = _altlar(_ayristirici()).get(tok[0]) if tok else None
    out = []
    for i, t in enumerate(tok):
        if "\x01" not in t:
            out.append(t)
            continue
        secenek = None
        if alt is not None and i > 0:
            for a in alt._actions:
                if tok[i - 1] in a.option_strings and a.choices:
                    secenek = next(iter(a.choices))
            if i == 1:
                poz = [a for a in alt._actions if not a.option_strings and a.choices]
                if poz:
                    secenek = next(iter(poz[0].choices))
        out.append(secenek or t.replace("\x01", "x"))
    return out


def ayristir(tok: list[str]) -> str | None:
    """Hata iletisi; ayrıştırılabiliyorsa None. Yalnız zorunlu argümanı eksik düz komut anışı hata sayılmaz."""
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            _ayristirici().parse_args(tok)
    except SystemExit as e:
        if e.code:
            msg = err.getvalue().strip().splitlines()[-1]
            return None if "arguments are required" in msg else msg
    # argparse kısaltmayı kabul eder (`--zaman` → `--zamanlayici`); belge tam adı yazmalı.
    alt = _altlar(_ayristirici()).get(tok[0])
    if alt is not None:
        adlar = {o for a in alt._actions for o in a.option_strings}
        for t in tok[1:]:
            if t == "--":
                break
            if t.startswith("--") and t.split("=")[0] not in adlar:
                return f"tam adı olmayan seçenek: {t.split('=')[0]}"
    return None


def _imza(f: Path) -> set[str]:
    s = set()
    for g, _, metin in ornekler():
        if g != f:
            continue
        tok = _yorumsuz(metin).split()
        komut = [t for t in tok[:2] if re.fullmatch(r"[a-z][a-z0-9-]*", t)]
        bayrak = sorted({t.split("=")[0] for t in tok if t.startswith("--") and t != "--"})
        s.add(" ".join(komut) + " " + " ".join(bayrak))
    return s


class BelgeKomutlari(unittest.TestCase):
    def test_ornekler_bulunur(self):
        # Çıkarıcı bozulursa testler boşa geçer: belgelerde yüzlerce örnek var.
        self.assertGreater(sum(1 for _ in ornekler()), 300)

    def test_her_ornek_ayristirilir(self):
        hatalar = []
        for f, n, metin in ornekler():
            secenekler = _belirteclere(metin)
            if secenekler is None:
                hatalar.append(f"{f.relative_to(KOK)}:{n}: tırnak kapanmıyor: {metin[:80]}")
                continue
            for tok in secenekler:
                msg = ayristir(tok)
                if msg:
                    hatalar.append(f"{f.relative_to(KOK)}:{n}: `bellek {' '.join(tok)[:90]}` → {msg[:200]}")
        self.assertEqual(hatalar, [], "\n".join(hatalar))

    def test_ingilizce_ve_turkce_kopyalar_ayni_komutlari_gosterir(self):
        ciftler = [(KOK / "README.md", KOK / "README.tr.md")]
        ciftler += [(p, p.with_name(p.stem + ".tr.md")) for p in sorted((KOK / "docs").glob("*.md"))
                    if not p.name.endswith(".tr.md") and p.with_name(p.stem + ".tr.md").exists()]
        farklar = []
        for en, tr in ciftler:
            a, b = _imza(en), _imza(tr)
            if a != b:
                farklar.append(f"{en.name}: yalnız EN {sorted(a - b)} · yalnız TR {sorted(b - a)}")
        self.assertEqual(farklar, [], "\n".join(farklar))

    def test_her_komut_ve_eylem_belgelenmis(self):
        gorulen = set()
        for _, _, metin in ornekler():
            tok = metin.split()
            gorulen.add(tok[0])
            for t in tok[1:2]:
                gorulen.update(f"{tok[0]} {s}" for s in t.split("\x00"))
        eksik = []
        for ad, alt in _altlar(cli.build_parser()).items():
            if ad not in gorulen:
                if ad not in _BELGESIZ_IZINLI:
                    eksik.append(ad)
                continue
            for a in alt._actions:
                if not a.option_strings and a.choices:
                    eksik += [f"{ad} {c}" for c in a.choices
                              if f"{ad} {c}" not in gorulen and f"{ad} {c}" not in _BELGESIZ_IZINLI]
        self.assertEqual(eksik, [], "belgelenmemiş komut/eylem (belgele ya da _BELGESIZ_IZINLI'ya gerekçeyle ekle)")

    def test_izin_listesi_bayatlamaz(self):
        # Belgelenen ya da kaldırılan komut izin listesinde kalmasın.
        ap = cli.build_parser()
        gecerli = set()
        for ad, alt in _altlar(ap).items():
            gecerli.add(ad)
            for a in alt._actions:
                if not a.option_strings and a.choices:
                    gecerli.update(f"{ad} {c}" for c in a.choices)
        self.assertEqual(sorted(set(_BELGESIZ_IZINLI) - gecerli), [])

    def test_yardim_metni_eylemleri_sayar(self):
        # `bellek --help-all` (ve `<komut> --help`) her komutun eylemlerini adıyla göstermeli (eylem eklenip yardım
        # unutulmasın). CLI sadeleştirme: kısa ana yardım günlük komutlar dışında yalnız adları sayar.
        ap = cli.build_parser()
        sub = next(a for a in ap._actions if isinstance(a, argparse._SubParsersAction))
        yardim = dict(cli._KOMUT_YARDIM)
        tum = cli._tum_yardim()
        self.assertTrue(all(y in tum for y in yardim.values()))
        eksik = []
        for ad, alt in sub.choices.items():
            for a in alt._actions:
                if a.option_strings or not a.choices:
                    continue
                for c in a.choices:
                    desen = r"(?<![\w-])" + re.escape(c) + r"(?![\w-])"
                    if not re.search(desen, yardim.get(ad, "")) and not re.search(desen, a.help or ""):
                        eksik.append(f"{ad} {c}")
        self.assertEqual(eksik, [])


class KirikBoru(unittest.TestCase):
    def test_okuyan_erken_kapanirsa_sessiz_cikar(self):
        # `bellek recap | head`: okuyan kapanınca yığın izi ya da "beklenmeyen iç hata" kaydı olmamalı.
        class Kapali(io.StringIO):
            def write(self, s):
                raise BrokenPipeError(32, "Broken pipe")

        err = io.StringIO()
        with contextlib.redirect_stdout(Kapali()), contextlib.redirect_stderr(err):
            from bellek.commands import query
            orijinal = query.cmd_recap
            try:
                query.cmd_recap = lambda args: print("{}") or 0
                rc = cli.main(["recap"])
            finally:
                query.cmd_recap = orijinal
        self.assertEqual(rc, 141)
        self.assertEqual(err.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
