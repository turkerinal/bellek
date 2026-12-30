"""Komut tanımları ve yardım metinleri."""

from __future__ import annotations

import argparse

from .. import ATIF, __version__, gate, schema
from . import (
    box, commit, delegation, devices, extensions, health, jobs, model, nightly, permission, privacy,
    proposals, query, records, setup, status, sync, tasks, update, vectors, web,
)
from .delegation import _TekSecenek
from .jobs import _is_parser
from .records import _status_decision


# CLI sadeleştirme (0.121): ana yardım komutları gruplar; günlük komutlar açıklamalı, ötekiler yalnız adıyla.
# Bütün komutlar ve eski çağrılar aynen çalışır; tam açıklamalı liste `bellek --help-all`, ayrıntı `<komut> --help`.
# (başlık, açıklamalı mı, komutlar) — yeni komut buraya eklenmeli (tests/test_cli_yardim.py denetler).
KOMUT_GRUPLARI: tuple[tuple[str, bool, tuple[str, ...]], ...] = (
    ("Günlük", True, ("recall", "write", "show", "task", "card", "status", "doctor")),
    ("Kayıt bakımı", False, ("dispute", "archive", "restore", "unut", "konu", "karar", "ders", "hata", "recap",
                             "prefs", "projects")),
    ("Kurulum ve güncelleme", False, ("setup", "update", "rollback", "install", "init")),
    ("Senkron, yedek ve cihazlar", False, ("sync", "github", "git", "backup", "canary", "cihaz", "is", "kutu")),
    ("Ajanlar ve otomasyon", False, ("devret", "model", "soru", "zamanla", "web", "gece", "otonom", "iste", "uzak-onay", "yetki",
                                      "istatistik")),
    ("Ekler ve entegrasyonlar", False, ("extra", "openchamber", "ortak", "vektor")),
    ("İç araçlar (kancalar ve gece turu çağırır)", False, ("night", "proposals", "index", "skill", "commit",
                                                           "gate", "gizlilik")),
    ("Eski adlar (çalışır; yerine sync, update)", False, ("senkron", "guncelleme")),
)
# Ana komutun ve eski adının ortak alt işlemleri: `sync X` = `senkron X`, `update X` = `guncelleme X`.
_SENKRON_OP = ("durum", "otomatik", "hedef")
_SURUM_OP = ("durum", "kontrol", "ac", "kapat", "uygula")
_KOMUT_YARDIM: dict[str, str] = {}  # build_parser doldurur: komut → tek satır açıklama


def _ana_yardim() -> str:
    satirlar = ["kullanım: bellek <komut> [seçenekler]", "", "Markdown-kanonik, deterministik ajan hafızası", ""]
    for baslik, aciklamali, komutlar in KOMUT_GRUPLARI:
        if aciklamali:
            satirlar.append(f"{baslik}:")
            satirlar += [f"  {k:<8} {_KOMUT_YARDIM.get(k, '').split(';')[0].split(' (')[0]}" for k in komutlar]
        else:
            satirlar.append(f"{baslik}: {', '.join(komutlar)}")
    satirlar += ["", "Ayrıntı: bellek <komut> --help · tüm komutların açıklaması: bellek --help-all · sürüm: --version"]
    return "\n".join(satirlar) + "\n"


def _tum_yardim() -> str:
    satirlar = [f"bellek {__version__} — bütün komutlar", ""]
    for baslik, _, komutlar in KOMUT_GRUPLARI:
        satirlar.append(f"{baslik}:")
        satirlar += [f"  {k:<12} {_KOMUT_YARDIM.get(k, '')}" for k in komutlar]
        satirlar.append("")
    return "\n".join(satirlar)


class _TumYardim(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        print(_tum_yardim(), end="")
        parser.exit()


class _AnaYardim(argparse.ArgumentParser):
    def format_help(self) -> str:
        return _ana_yardim()


# Günlük komutların `--help` sonundaki kısa örnekler (ilk kullanım için; kasa kökündeki başlatıcıyla, PATH kurulumu gerekmez).
_ORNEK_WRITE = """örnek (kasa dizininde; PATH'te kuruluysa yalnız bellek de olur):
  ./bellek write --kind preference --text "Yanıtlar kısa ve sade olsun."
  ./bellek write --kind decision --text "Veritabanı olarak PostgreSQL seçildi." --scope web-sitesi"""
_ORNEK_RECALL = """örnek (kasa dizininde; PATH'te kuruluysa yalnız bellek de olur):
  ./bellek recall "kısa yanıt"
  ./bellek recall "veritabanı" --scope web-sitesi --explain"""
_ORNEK_SHOW = """örnek (kasa dizininde; PATH'te kuruluysa yalnız bellek de olur):
  ./bellek show @a1b2              # recall çıktısındaki kısa kimlik
  ./bellek show @a1b2 --detay      # kaynak, alıntı ve karar geçmişiyle"""


_ORNEK_MODEL = """örnek (kasa dizininde; PATH'te kuruluysa yalnız bellek de olur):
  ./bellek model                              # tablo, kotalar ve öneriler
  ./bellek model onayla hepsi                 # bütün önerileri uygula
  ./bellek model sec hafif haiku              # başa koy, öncekiler yedek kalsın
  ./bellek model sec orta sonnet#high,codex:gpt-6.2-sol   # sırayı baştan yaz"""
_KADEMELER = ("hafif", "orta", "guclu")


def build_parser() -> argparse.ArgumentParser:
    ap = _AnaYardim(prog="bellek", description="Markdown-kanonik, deterministik ajan hafızası",
                    formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"bellek {__version__}\n{ATIF}")
    ap.add_argument("--help-all", action=_TumYardim, nargs=0, help="bütün komutlar ve açıklamaları")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<komut>", parser_class=argparse.ArgumentParser)

    def p(name, fn, help_, ornek=None):
        _KOMUT_YARDIM[name] = help_
        kw = {"epilog": ornek, "formatter_class": argparse.RawDescriptionHelpFormatter} if ornek else {}
        sp = sub.add_parser(name, description=help_, **kw)
        sp.add_argument("--vault")
        sp.add_argument("--json", action="store_true")
        sp.set_defaults(fn=fn)
        return sp

    _records(p)
    _tasks(p)
    _queries(p)
    _maintenance(p)
    _permissions(p)
    _installation(p)
    _delegation(p)
    _sync(p)
    _status(p)
    _devices(p)
    return ap


def _records(p) -> None:
    s = p("init", records.cmd_init, "vault oluştur")
    s.add_argument("path", nargs="?")
    s.add_argument("--default", action="store_true", help="~/.config/bellek/config.json'a varsayılan vault olarak yaz")

    s = p("write", records.cmd_write, "kayıt yaz (tek yazma yolu)", ornek=_ORNEK_WRITE)
    s.add_argument("--kind", required=True, choices=schema.KINDS,
                   help="kayıt türü: preference tercih, fact bilgi, decision karar, task iş, lesson ders, "
                        "procedure yöntem, episode olay")
    s.add_argument("--text", required=True, help="tek satırlık kayıt metni; aramada ve kartta görünen budur")
    s.add_argument("--body", help="uzun ayrıntı (gövde)")
    s.add_argument("--body-file", help="gövdeyi dosyadan oku")
    s.add_argument("--scope", help="proje adı; verilmezse çalışma klasörüne uyan kayıtlı proje, uyan yoksa global "
                                   "(her projede görünür)")
    s.add_argument("--source-type", choices=schema.SOURCE_TYPES,
                   help="kaynak türü; verilmezse --quote ile session: dışı bir --ref varsa file, yoksa tool")
    s.add_argument("--ref", help="kaynak: dosya yolu, URL ya da oturum; verilmezse bu oturum")
    s.add_argument("--quote", help="kaynaktan birebir alıntı")
    s.add_argument("--entity", help="--attribute ile: aynı varlık ve özellik için yeni kayıt eskisinin yerini alır")
    s.add_argument("--attribute", help="ör. --entity user --attribute hitap")
    s.add_argument("--agent")
    s.add_argument("--supersedes", action="append")
    s.add_argument("--state", choices=schema.TASK_STATES)
    s.add_argument("--due", help="son tarih (YYYY-AA-GG)")
    s.add_argument("--pattern")
    s.add_argument("--why-wrong")
    s.add_argument("--applies-to", action="append")
    s.add_argument("--topic", help="konu (preference/lesson): kartta dizine iner, konu geçince tam gelir (ör. agy); "
                                        "başka türde etiket olarak saklanır")
    s.add_argument("--tag", action="append", help="eşanlamlı/anahtar etiket (aranabilir); 2-5 öner")
    s.add_argument("--private", action="store_true", help="otomatik bağlama hiç girmez; yalnız --include-private ile")
    s.add_argument("--evidence", action="append", help="kanıt yolu/URL")
    s.add_argument("--skill-json")
    s.add_argument("--session")
    s.add_argument("--authored-by", choices=("agent", "user"), help="kaydı kim yazdı: user (kullanıcı) ya da agent")
    s.add_argument("--user-quote", help="kullanıcının kendi sözleri; oturumu ve kaynağı belirleyip alıntıyı doğrular")

    for name, action in (("dispute", "dispute"), ("archive", "archive"), ("restore", "restore")):
        s = p(name, lambda a, act=action: _status_decision(a, act), f"kayıt için {action} kararı yaz")
        s.add_argument("id")
        s.add_argument("--reason", required=True)
        s.add_argument("--code")

    s = p("unut", records.cmd_forget, "kaydı unut: varsayılan gizle (tombstone); --tamamen yalnız terminalden siler")
    s.add_argument("id")
    s.add_argument("--neden", required=True, help="gerekçe (kayda YAZILMAZ: tombstone unutulan içeriği tekrarlamaz)")
    s.add_argument("--code", help="gerekçe kategorisi (tombstone'a reason_code olarak yazılır)")
    s.add_argument("--tamamen", action="store_true",
                   help="not dosyasını sil ve git geçmişi runbook'unu bas; yalnız etkileşimli terminal")

    s = p("konu", records.cmd_konu, "konu katmanı: listele | oner (konusuz kayda öneri) | ata <id>... --konu <konu|->")
    s.add_argument("op", nargs="?", choices=("oner", "ata"))
    s.add_argument("ids", nargs="*")
    s.add_argument("--konu")


def _tasks(p) -> None:
    s = p("extra", extensions.cmd_extra, "isteğe bağlı ek paketler: guncelle | liste | ara <sözcük...> | goster <ad> | kur <ad> | otomatik | "
          "kapat / ac bellek-servis (kendiliğinden kurulan denetim servisi) | tamamla (eksikse kurar; iç adım)")
    s.add_argument("op", choices=("guncelle", "liste", "ara", "goster", "kur", "otomatik", "kapat", "ac", "tamamla"))
    s.add_argument("ad", nargs="?")
    s.add_argument("words", nargs="*")
    s.add_argument("--hedef", help="kur: kopyalanacak klasör (varsayılan: projeler klasörü/<ad>)")
    s.add_argument("--guncelle", action="store_true", help="kur: var olan hedefin üzerine paket dosyalarını yaz")

    s = p("task", tasks.cmd_task, "işler: add | set <id> --state | done <id> | list")
    s.add_argument("op", choices=("add", "done", "set", "list"))
    s.add_argument("text_or_id", nargs="?")
    s.add_argument("--state", choices=schema.TASK_STATES)
    s.add_argument("--due")
    s.add_argument("--owner")
    s.add_argument("--evidence", action="append")
    s.add_argument("--strict", action="store_true", help="kanıtsız kapatılamaz (completion contract)")
    s.add_argument("--cihaz", help="işi bir cihaza bırak (cihaz:<ad> etiketi); list: yalnız o cihazın işleri")
    s.add_argument("--body", help="add: adımlar ve ayrıntı (gövde); not sonradan elle düzenlenmez")
    s.add_argument("--body-file", help="add: gövdeyi dosyadan oku")
    s.add_argument("--scope")
    s.add_argument("--all", action="store_true")

    s = p("recap", query.cmd_recap, "son N günün olayları")
    s.add_argument("--days", type=int, default=7)
    s = p("prefs", query.cmd_prefs, "bağlam modu: normal | ekonomik | manuel")
    s.add_argument("mode", nargs="?", choices=("normal", "ekonomik", "manuel"))
    s.add_argument("--short-ids", choices=("on", "off"), help="kartta ve kanca bağlamında kısa kimlik [@xxxx] (S-88/S-107; varsayılan açık)")
    s.add_argument("--dikkat", choices=("on", "off"), help="kartta bekleyen dikkat satırı (S-106; varsayılan açık)")
    s.add_argument("--reply-language", metavar="DİL",
                   help="yanıt dili (ör. Turkish): kartın en üst satırına girer, soru başka dilde olsa da uyulur; "
                        "off kaldırır (yoksa yanıt dilini belirten etiketli kayıttan bulunur)")


def _queries(p) -> None:
    s = p("recall", query.cmd_recall, "kayıtlarda ara", ornek=_ORNEK_RECALL)
    s.add_argument("query", help="aranacak sözcükler")
    s.add_argument("--scope", help="bu projede ara, global kayıtlar da gelir; verilmezse çalışma klasörüne uyan proje, "
                                   "uyan yoksa global")
    s.add_argument("--agent")
    s.add_argument("--isolate", action="store_true", help="yalnız bu ajanın kayıtları (mühürlü oy)")
    s.add_argument("--kinds", help="yalnız bu türler, virgülle (ör. preference,decision)")
    s.add_argument("--limit", type=int, help="en çok kaç sonuç")
    s.add_argument("--as-of", help="ISO-8601 UTC: o andaki geçerli hafıza")
    s.add_argument("--explain", action="store_true", help="her sonucun neden döndüğünü göster")
    s.add_argument("--strict", action="store_true", help="kancanın kullandığı sıkı kapı (varsayılan: açık sorgu modu)")
    s.add_argument("--include-private", action="store_true", help="--private ile yazılmış kayıtları da ara")
    s.add_argument("--no-vector", action="store_true", help="isteğe bağlı vektör aramasını bu sorguda kapat")

    s = p("vektor", vectors.cmd_vektor, "isteğe bağlı vektör (gömme) araması: kur / durum / serve / kapat / kaldir (S-79)")
    s.add_argument("op", choices=("kur", "durum", "serve", "kapat", "kaldir"))
    s.add_argument("--python", help="kur: sanal ortamın Python'u (varsayılan: bu Python)")
    s.add_argument("--gpu", action="store_true", help="kur: NVIDIA GPU ile (CUDA 13; açılmazsa CPU). Yalnız `kur`: CPU'ya döner")
    s.add_argument("--vcredist", action="store_true", help="kur (Windows): eksikse Microsoft Visual C++ çalışma kitaplığını sormadan kur (yönetici onayı)")

    s = p("show", query.cmd_show, "kaydı ve türetilmiş durumunu göster; birden çok kimlik (tam ya da @kısa, en çok 10) tek çağrıda",
          ornek=_ORNEK_SHOW)
    s.add_argument("id", nargs="+", help="kayıt kimliği: tam ad ya da recall çıktısındaki kısa kimlik (@xxxx)")
    s.add_argument("--detay", action="store_true", help="tüm üst bilgileri, alıntı ve karar geçmişini göster")
    s = p("card", query.cmd_card, "oturum kartını üret")
    s.add_argument("--breakdown", action="store_true", help="kartın karakter dökümü (önek/kimlik/metin payı; metin basılmaz)")
    s.add_argument("--ozet", action="store_true", help="kartta birleşik gösterilen kurallar ve asılları")
    s.add_argument("--ozet-sil", metavar="ID", help="kaydı içeren özeti kaldır, asıl satırlara dön (yeniden birleştirilmez)")
    s.add_argument("--short-ids", choices=("on", "off"), help="bu çağrı için kısa kimliği zorla (prefs'e yazmaz; önizleme)")
    s.add_argument("--scope")
    s.add_argument("--agent")
    s = p("index", query.cmd_index, "indeks: rebuild | status | catch-up")
    s.add_argument("op", choices=("rebuild", "status", "catch-up"))
    s = p("doctor", health.cmd_doctor, "sağlık denetimi")
    s.add_argument("--fix-safe", action="store_true")
    s.add_argument("--adopt", nargs="+", metavar="ID",
                   help="log karşılığı olmayan (yazım çöküşünden kalan) notu benimse; yalnız etkileşimli terminal")


def _maintenance(p) -> None:
    s = p("openchamber", extensions.cmd_openchamber, "OpenChamber/OpenCode ayarlarının bellek'le uyumu")
    s = s.add_mutually_exclusive_group()
    s.add_argument("--otomatik", choices=("ac", "kapat"), help="bu cihazın otomatik ayar tercihini değiştir")
    s.add_argument("--uygula", action="store_true", help="önerilen bütün OpenChamber/OpenCode ayarlarını kur (sizin değiştirdikleriniz dahil), yabancı araçlı küresel skill'leri yasakla")
    s.add_argument("--oto", action="store_true", help="sessiz otomatik kurulum (oturum başı kancası çağırır; sizin değiştirdiğinize dokunmaz)")
    s = p("ortak", extensions.cmd_ortak, "CLI'lar arası ortak MCP sunucuları ve skill'ler (OpenCode, Claude Code, agy, Codex, Hermes)")
    s.add_argument("--uygula", action="store_true", help="eksik MCP/skill'i öteki CLI'lara ekle (var olanın üzerine yazmaz)")
    s = p("night", nightly.cmd_night, "gece turu")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--llm", action="store_true", help="LLM denetimi: benzer çiftleri iki modelle değerlendir, ikisi de 'aynı olgu' derse arşivle")
    s.add_argument("--bakim", action="store_true",
                   help="--llm ile: yalnız kart ve doktor bakımı (gün içi bakım turu; yinelenme denetimi yok, S-125)")
    s.add_argument("--env-file", help="ortamı bu dosyadan yükle (gece.env; Windows/macOS zamanlayıcısı kullanır)")
    s = p("gece", nightly.cmd_gece, "zamanlanmış gece LLM denetimi: kur / durum / kaldir / bakim (gün içi bakım turu) "
                            "/ ozet-model (S-67, S-107, S-108, S-125, S-156)")
    s.add_argument("op", choices=("kur", "durum", "kaldir", "bakim", "ozet-model"))
    s.add_argument("deger", nargs="?", help="ozet-model: kart özeti için 'cli:model' (opencode, claude, agy); '-' gece "
                                            "arka ucuna döner; verilmezse seçimi gösterir")
    s.add_argument("--tazele", action="store_true", help="durum: kalan uyarıları doctor'u şimdi çalıştırarak ölç")
    s.add_argument("--kapat", action="store_true", help="bakim: gün içi bakım turunu kaldır")
    s.add_argument("--cli", choices=("opencode", "claude"), help="kur: CLI arka ucunu zorla (verilmezse otomatik: opencode → claude)")
    s.add_argument("--base", help="kur: alternatif OpenAI uyumlu uç nokta URL'si (BELLEK_LLM_BASE)")
    s.add_argument("--model", help="kur: model adı (CLI: --model; uç nokta: sohbet/kart modeli)")
    s.add_argument("--key-env", help="kur: API anahtarını bu ortam değişkeninden okuyup 0600 dosyaya yazar")
    s.add_argument("--key-file", help="kur: API anahtarını içeren mevcut 0600 dosya yolu (vault dışında)")
    s.add_argument("--provider", help="kur: OpenCode kimlik deposu hesap adı (BELLEK_LLM_PROVIDER)")
    s.add_argument("--saat", default="03:30", help="kur: günlük çalışma saati HH:MM (varsayılan 03:30)")
    s.add_argument("--zincir", help="kur: yedek zinciri, sırayla denenir: 'opencode:hesap/model, opencode:hesap2/model, "
                                    "claude:sonnet' (bir halka düşerse sonraki; --cli/--model yerine)")
    s.add_argument("--timeout", type=int, help="kur: ilk yanıt süresi, saniye (BELLEK_LLM_TIMEOUT); yanıt başladıysa BELLEK_LLM_MAX_TIMEOUT tavanına kadar beklenir")
    s = p("proposals", proposals.cmd_proposals, "öneriler: list | show <id> | approve <id> | reject <id> | revive <id>")
    s.add_argument("--detay", action="store_true", help="show: kanıt özetleri dahil ham öneri")
    s.add_argument("op", choices=("list", "show", "approve", "reject", "revive"))
    s.add_argument("id", nargs="?")
    s.add_argument("--reason")
    s.add_argument("--all", action="store_true")
    s.add_argument("--kanal", choices=("telegram",),
                   help="approve/reject: etkileşimsiz insan kanalı (Telegram düğmesi); ajan ortamında RET")
    s.add_argument("--kimlik", help="--kanal ile: kararı veren kullanıcının kanal kimliği (sayısal)")
    s = p("projects", tasks.cmd_projects, "proje kayıt defteri: add | list | which | dir")
    s.add_argument("op", choices=("add", "list", "which", "dir"))
    s.add_argument("id", nargs="?")
    s.add_argument("--path", action="append")
    s.add_argument("--title")


def _permissions(p) -> None:
    s = p("otonom", permission.cmd_otonom, "onay soran işleri sormadan yap (uzak sunucu, SSH, Telegram, kendi ajanın): "
                                 "durum | ac | kapat")
    s.add_argument("op", choices=("durum", "ac", "kapat"))
    s = p("uzak-onay", permission.cmd_uzak_onay, "ekrandaki onayları Telegram'dan vermek (tek dokunuş; geri alınamaz işlerde PIN): "
                                       "durum | kur | kapat | bekleyenler; varsayılan kapalı, yalnız kullanıcı "
                                       "terminalinden açılır. İkinci cihaz (S-197): ana cihazda uydu-ekle | uydu-cikar | "
                                       "uydu-anahtar | uydu-role (aracı), uyduda uydu-kur | uydu-dinle (aracının çağırdığı iç eylem)")
    s.add_argument("op", choices=("durum", "kur", "kapat", "bekleyenler", "uydu-kur", "uydu-ekle", "uydu-cikar",
                                  "uydu-anahtar", "uydu-role", "uydu-dinle"))
    s.add_argument("--sohbet", action="append", help="kur: izinli Telegram sohbet kimliği (tekrarlanabilir)")
    s.add_argument("--onaylayan", help="uydu-kur: ana cihazın açık imza anahtarı (ssh-ed25519 AAAA…)")
    s.add_argument("--cihaz", help="uydu-ekle/uydu-cikar: uydunun kasadaki adı ya da kimliği")
    s.add_argument("--ssh", help="uydu-ekle: kullanıcı@adres ya da `kasa` (SSH yok; kasa kutusu üzerinden)")
    s.add_argument("--kimlik", help="uydu-ekle: uyduya girişte kullanılan SSH anahtar dosyası")
    s.add_argument("--bellek-yolu", dest="bellek_yolu", help="uydu-ekle: uydudaki bellek komutunun tam yolu")
    s.add_argument("--omur", type=int, help="kur: istek ömrü, saniye (60–1800, varsayılan 600)")
    for ad_ in ("iste",):
        s = p(ad_, permission.cmd_iste, "onay gereken komutu kullanıcıya sorar (sohbete yazılan onay kodu, kendi terminali ya da Telegram; düzeyi "
                             "motor belirler: onaysız / tek dokunuş / PIN), onaylanırsa bir kez çalıştırır")
        s.add_argument("--neden", help="onay sorusunda gösterilecek somut gerekçe (zorunlu)")
        s.add_argument("--kod", help="kullanıcının ekranda gördüğü 4 haneli onay kodu (kullanıcı yazar; tahmin edilmez)")
        s.add_argument("--telegram-bekle", dest="telegram_bekle", help=argparse.SUPPRESS)
        s.add_argument("--onay-bekle", dest="onay_bekle", action="store_true",
                       help="onay bekleme turu (en çok 50 sn, ön planda): Telegram onayı ya da kullanıcının sohbete yazdığı kod gelirse "
                            "komutu çalıştırır (0); gelmezse 3 (yeniden çalıştır); istek kapandıysa 2")
        s.add_argument("komut", nargs=argparse.REMAINDER,
                       help="`--` sonrası komut; bileşik kabuk komutu tek (tırnaklı) argüman olarak verilir")
    s = p("yetki", permission.cmd_yetki, "dar sudo yetkisi: durum | kur | calistir | kaldir | denetle; onaylı bakım "
                              "komutları şifresiz (bu cihazın şifresi saklanmaz)")
    s.add_argument("op", choices=("durum", "kur", "calistir", "kaldir", "denetle"))
    s.add_argument("eylem", nargs="*")
    s.add_argument("--cikti", help="kurulum/kaldırma betiğinin yazılacağı dosya")
    s.add_argument("--neden", help="calistir: root işleminin somut gerekçesi (onay sorusunda gösterilir)")
    s.add_argument("--cihaz", help="calistir: işlemi bu cihazda saklı parolasıyla yap (işlemler: `bellek cihaz parola-durum`)")
    s.add_argument("--onaysiz", action="store_true", help="kur: her çalıştırmada kullanıcı onayı İSTEME (önerilmez)")
    p("skill", extensions.cmd_skill, "skill kayıtlarından SKILL.md üret")


def _installation(p) -> None:
    s = p("setup", setup.cmd_setup, "taşınabilir vault: motoru göm + tüm hostları + skill'leri kur")
    s.add_argument("path", nargs="?")
    s.add_argument("--host", action="append", choices=("claude", "codex", "opencode", "agy", "antigravity", "hermes", "kiro", "pi", "omp"))
    s.add_argument("--python", help="kancalarda yorumlayıcı (varsayılan: python3; Windows: py -3)")
    s.add_argument("--no-git", action="store_true", help="vault'u git ile izleme (varsayılan: izle)")
    s.add_argument("--projects", help="proje çalışma klasörü (varsayılan: vault'un yanındaki bellek-projects/)")
    s.add_argument("--no-projects", action="store_true", help="proje çalışma klasörü oluşturma")
    s.add_argument("--no-vektor", action="store_true", help="kurulumda CPU vektör aramasını kurma (varsayılan: kur; BELLEK_VEKTOR=0 de atlar)")
    s.add_argument("--vektor", action="store_true", help="uyumluluk bayrağı (CPU vektör araması artık varsayılan açık)")
    s.add_argument("--no-gece", action="store_true", help="kurulumda gece LLM denetimini kurma (varsayılan: kur)")
    s.add_argument("--cihazdan", metavar="ID", help="kasadaki bu cihazın parçalarını (belirteçler, MCP, skill'ler) bu "
                   "cihaza kur; yeni klonda kasada tek cihaz varsa kendiliğinden kurulur")
    s.add_argument("--no-cihaz-parcalari", action="store_true", help="kasadaki cihaz parçalarını kurma")
    s.add_argument("--gece", action="store_true", help="uyumluluk bayrağı (gece LLM denetimi artık varsayılan açık)")
    s.add_argument("--no-openchamber", action="store_true", help="bu cihazda otomatik OpenChamber ayarlarını kapat (geri aç: openchamber --otomatik ac)")
    s.add_argument("--vcredist", action="store_true", help="Windows: vektör için eksikse Microsoft Visual C++ çalışma kitaplığını kur (resmi paket, yönetici onayı)")
    s.add_argument("--dil", help="kullanıcının dili: tr, en ya da dilin adı (ör. Deutsch); Core.md ve yapılandırmaya yazılır")
    s.add_argument("--sihirbaz", action="store_true", help="etkileşimli kurulum sihirbazını zorla aç (dil → işletim sistemi → varsayılanlar)")
    s.add_argument("--sorusuz", action="store_true", help="terminalde bile sihirbazı açma; bayraklarla/varsayılanlarla kur")
    s.add_argument("--otonom", choices=("dugme", "pin", "kapali"), help="onay soran işleri sormadan yap; dugme: tek dokunuşluk "
                   "işler (yeni kasada varsayılan; eski `pin` de bunu açar, PIN düzeyi her zaman sorulur), kapali: her onay sorulur")
    s = p("update", update.cmd_update, "gömülü motoru kaynaktan yenile (duman testi başarısızsa geri alır); "
          "sürüm bildirimi: durum | kontrol | ac | kapat [--depo URL] | uygula (onaydan sonra pull + update + doctor)")
    s.add_argument("op", nargs="?", choices=_SURUM_OP, help="sürüm bildirimi işlemi; verilmezse motor yenilenir")
    _surum_secenek(s)
    s.add_argument("--from", dest="source")
    s.add_argument("--check", action="store_true")
    p("rollback", update.cmd_rollback, "önceki gömülü motora dön")
    s = p("install", setup.cmd_install, "host kancalarını kur")
    s.add_argument("--refresh", action="store_true", help="kurulu taşınabilir hostları ve skill'leri bu motorla yeniden yaz")
    s.add_argument("--host", action="append", choices=("claude", "codex", "opencode", "agy", "antigravity", "hermes", "kiro", "pi", "omp"))
    s.add_argument("--portable", action="store_true", help="gömülü motoru ve göreli yolları kullan")
    s.add_argument("--uninstall", action="store_true")
    s = p("commit", commit.cmd_commit, "vault'u git'e işle (yazma kilidi altında)")
    s.add_argument("-m", "--message")
    s.add_argument("--onayla", nargs="+", metavar="YOL",
                   help="motor komutu dışında değişen korumalı yolu (politika, günlük, motor, kanca), gizli bilgi "
                        "taşıyan/taranamayan dosyayı, motor dışı commit'in şüphelisini ya da `taban`ı bilerek "
                        "onayla ve commit'e al; yalnız etkileşimli terminal")
    s.add_argument("--kanal", choices=("telegram",),
                   help="--onayla: etkileşimsiz insan kanalı (Telegram düğmesi); ajan ortamında RET")
    s.add_argument("--kimlik", help="--kanal ile: onayı veren kullanıcının kanal kimliği (sayısal)")
    s.add_argument("--geri-al", nargs="+", metavar="YOL",
                   help="motor komutu dışında değişen korumalı yolu ya da elle değişmiş notu geri al: commit'lenmemişse "
                        "HEAD'deki hâline, doctor'un gösterdiği motor dışı commit/D14 bulgusuysa güvenilen içeriğe "
                        "döndürüp motorla commit'le; ajan da çalıştırabilir, günlük geri alınmaz")


def _delegation(p) -> None:
    s = p("soru", delegation.cmd_soru, "başsız ajanın kullanıcıya sorusu: yonerge (modele verilecek biçim) | ayikla "
          "(stdin'deki yanıttan soruları JSON verir)")
    s.add_argument("op", choices=("yonerge", "ayikla"))
    s = p("model", model.cmd_model, "işin zorluğuna göre model: hafif, orta, güçlü işler için sıralı liste; araçları ve kotaları tarar, "
          "değişiklik önerir (onaysız uygulamaz)", ornek=_ORNEK_MODEL)
    s.add_argument("op", nargs="?", default="durum",
                   choices=("durum", "tara", "liste", "sec", "onayla", "reddet", "geri", "coz"),
                   help="durum (varsayılan) | tara (araçları şimdi yeniden oku; model çağırmaz) | liste [kademe] | sec <kademe> <model> | "
                        "onayla <kimlik…|hepsi> | reddet <kimlik…|hepsi> | geri (son değişikliği geri al) | coz <kademe> (şu an "
                        "kullanılabilir sıra)")
    s.add_argument("arg", nargs="*", metavar="KADEME|MODEL|KİMLİK")
    s.add_argument("--kademe", choices=_KADEMELER, help="liste: yalnız bu kademe")
    s.add_argument("--oto", action="store_true", help=argparse.SUPPRESS)
    s = p("zamanla", delegation.cmd_zamanla, "zamanlanmış ajan görevi (OpenChamber gerekmez; systemd/Görev Zamanlayıcısı/launchd)")
    s.add_argument("op", choices=("ekle", "liste", "sil", "dene", "duraklat", "surdur", "kademe", "calistir", "yokla"),
                   help="ekle (aynı ad varsa tanımı değiştirir) | liste | sil | dene (şimdi elle çalıştır) | duraklat | "
                        "surdur | kademe (var olan işi --kademe'ye bağlar) | calistir ve yokla (zamanlayıcı çağırır)")
    s.add_argument("ad", nargs="?", help="iş adı (küçük harf, rakam, '-')")
    s.add_argument("--istem", help="ajana verilecek istem")
    s.add_argument("--saat", metavar="HH:MM[,HH:MM]", help="yerel saat, virgülle birden çok; --gun yoksa her gün")
    s.add_argument("--gun", metavar="GÜN[,GÜN]", help="--saat ile: pzt, sal, çar, per, cum, cmt, paz")
    s.add_argument("--tarih", metavar="YYYY-MM-DD", help="--saat ile: tek seferlik iş")
    s.add_argument("--her", type=int, metavar="DK", help="gece yarısından sayarak her DK dakikada bir (15-1440)")
    s.add_argument("--ajan", choices=("claude", "opencode", "agy"), help="varsayılan: kurulu ilk CLI (--web: agy olmaz)")
    s.add_argument("--model", help="ana ajanın modeli (opencode: sağlayıcı/model)")
    s.add_argument("--efor", choices=("low", "medium", "high", "xhigh", "max"), help="düşünme düzeyi")
    s.add_argument("--kademe", choices=_KADEMELER, help="işin zorluğu: araç ve model her koşuda `bellek model` tablosundan seçilir")
    s.add_argument("--zincir", metavar="AJAN:MODEL,…", help="ana ajan kotada ya da hatalıysa sırayla denenecek yedekler")
    s.add_argument("--yaz", action="store_true", help="dosya değiştirebilsin (varsayılan salt okunur; onay ister)")
    s.add_argument("--on-betik", metavar="KOMUT", help="her koşuda önce çalışacak komut (kabuksuz; onay ister): çıkış 0 = "
                   "çıktısı modele veri olarak gider, 75 = iş yok, model açılmaz, diğeri = başarısız")
    s.add_argument("--web", action="store_true", help="tarayıcıyla web görevi (onay ister)")
    s.add_argument("--site", metavar="ALAN,…", help="--web: yalnız bu alan adları (yazılmazsa finans dışında bütün siteler)")
    s.add_argument("--sayfa", type=int, metavar="N", help="--web: en çok sayfa (1-100, varsayılan 20)")
    s.add_argument("--sure", type=int, metavar="SN", help="--web: en çok süre, saniye (30-3600, varsayılan 600)")
    s.add_argument("--yetki", choices=("oku", "form", "tam"),
                   help="--web: oku (varsayılan) | form (form doldurur, sıradan düğmeye basar) | tam (geri alınamaz adımı "
                        "her seferinde size sorar)")
    s.add_argument("--oturum", metavar="AD", help="--web: önceden açtığınız tarayıcı oturumu (varsayılan: hesapsız)")
    s.add_argument("--bildirim", choices=("sonuc", "hata"), help="sonuc: bulgu da bildirilir | hata (varsayılan)")
    s = p("web", web.cmd_web, "web görevi: araçsız model sitelerde gezer ve okur; form ve düğme "
          "--yetki ister; çalışan işi salt okunur izlemek için `web izle`")
    s.add_argument("gorev", nargs="*", metavar="GÖREV",
                   help="tırnak içinde görev metni; ya da ayrı sözcüklerle: izle [AD|KOŞU] (çalışan web işini salt "
                        "okunur izle), surucu ac | surucu kapat (ek paketin tarayıcısını onaylar), oturum ac AD "
                        "[--site …], oturum liste, oturum sil AD")
    s.add_argument("--site", action="append", default=[], metavar="ALAN,…",
                   help="yalnız bu alan adlarında gez, ör. ornek.com,belge.ornek.org; alt alanlar dahildir "
                        "(yazılmazsa finans dışında bütün siteler)")
    s.add_argument("--ajan", choices=("claude", "opencode"), help="varsayılan: kurulu ilk CLI (claude, opencode)")
    s.add_argument("--model", help="claude: haiku/sonnet/…; opencode: sağlayıcı/model")
    s.add_argument("--efor", choices=("low", "medium", "high", "xhigh", "max"),
                   help="düşünme düzeyi (opencode'da --model ile)")
    s.add_argument("--sayfa", type=int, default=20, metavar="N", help="en çok kaç sayfa açılır (1-100, varsayılan 20)")
    s.add_argument("--sure", type=int, default=600, metavar="SN", help="toplam süre sınırı, saniye (30-3600, varsayılan 600)")
    s.add_argument("--goster", action="store_true", help="tarayıcı penceresini görünür aç")
    s.add_argument("--acma", action="store_true", help="izle: yerel adresi tarayıcıda kendiliğinden açma")
    s.add_argument("--oturum", metavar="AD", help="`oturum ac` ile saklanan girişle çalış; hesabınızdaki sayfa metinleri "
                                                    "model sağlayıcısına gider (insan onayı ister)")
    s.add_argument("--yetki", choices=("oku", "form", "tam"), default="oku",
                   help="oku (varsayılan): düğme ve form yapılmaz, listelenir; form: sıradan form adımları yapılır; tam: "
                        "geri alınamaz her işlem ayrıca sorulur (form ve tam insan onayı ister)")
    s.add_argument("--finans", action="store_true", help="banka, yatırım ya da ödeme sitesi: her seferinde insan onayıyla "
                                                         "ve yalnız `oku` yetkisiyle")
    s.add_argument("--durum", action="store_true", help="tarayıcı ve model CLI'si hazır mı")
    s = p("devret", delegation.cmd_devret, "işi öteki CLI'ye ver (claude ↔ opencode ↔ agy ↔ codex) ya da sürüye (paralel); sonuç "
          "döner, devir hafızaya yazılır")
    s.add_argument("--to", metavar="HEDEF",
                   help="claude | opencode | agy | codex; virgülle birden çok (sürü, paralel) ya da hepsi "
                        "(çağıran dışındaki kurulu CLI'ler)")
    s.add_argument("--kademe", choices=_KADEMELER,
                   help="işin zorluğu (hafif: özet, tarama · orta: kod, hata · guclu: mimari, güvenlik). Tek başına: `bellek model` "
                        "tablosundaki ilk kullanılabilir araç ve model; --to ile: o aracın bu kademedeki modeli")
    s.add_argument("--worktree", action="store_true",
                   help="--mode yaz --to a,b ile temiz Git projesinde her hedefe ayrı dal ve klasör açar; "
                        "otomatik birleştirme yok")
    s.add_argument("--pay", action="append", default=[], metavar="HEDEF=GÖREV",
                   help="--worktree: ortak göreve ek olarak her hedefin kendi işini bir kez belirtin")
    s.add_argument("--tur", type=int, choices=(1, 2), default=1,
                   help="sürü: 2 = her ajan ötekilerin yanıtını görüp kendi yanıtını düzeltir (yaklaşık iki kat çağrı)")
    s.add_argument("--hakem", choices=("claude", "opencode", "agy", "codex"),
                   help="sürü: sonunda bu CLI bütün yanıtları birleştirir (ortak, çelişki, nihai yanıt)")
    s.add_argument("--efor", choices=("low", "medium", "high", "xhigh", "max"),
                   help="düşünme düzeyi (claude/agy --effort, codex model_reasoning_effort, opencode model#varyant)")
    s.add_argument("gorev", nargs="*", help="görev metni (gereken bağlamı içersin); --review'da tanım (spec)")
    s.add_argument("--model", help="claude: sonnet/opus/…; opencode: sağlayıcı/model; agy: model kimliği (`agy models`); "
                                   "codex: gpt-… (kademe yerine geçer); sürüde hedef başına: claude=haiku,codex=gpt-6.3-astra")
    s.add_argument("--mode", choices=("oku", "yaz"), default="oku", action=_TekSecenek,
                   help="oku (varsayılan): salt okunur, yalnız okuma/arama araçları; Bash dahil yazabilen araç ve MCP "
                        "yok (agy: plan modu); yaz: başsız geniş yetkiyle düzenler ve komut çalıştırır (claude acceptEdits, "
                        "opencode --auto, agy Auto; agy her zaman --sandbox)")
    s.add_argument("--devam", metavar="OTURUM|İŞ",
                   help="önceki devrin oturumunu sürdür (iş birliği); iş kimliği (dv-…) verilirse hedef, oturum, mod ve "
                        "klasör kayıttan gelir, yarım kalan işte asıl görev yeniden verilir")
    s.add_argument("--isler", action="store_true", help="bu cihazdaki son devir işleri (durum, oturum, mod)")
    s.add_argument("--durdur", metavar="İŞ", help="çalışan devri durdur (önce SIGTERM, sonra SIGKILL; bütün süreç ağacı)")
    s.add_argument("--limit", type=int, help="--isler: en çok kaç iş (varsayılan 20)")
    s.add_argument("--timeout", type=int)
    s.add_argument("--cwd", help="devredilen CLI'nin çalışma dizini (varsayılan: şimdiki)")
    s.add_argument("--scope")
    s.add_argument("--session")
    s.add_argument("--no-record", action="store_true", help="devri hafızaya yazma")
    s.add_argument("--review", action="store_true",
                   help="taze bağlamlı kod incelemesi: tanım + diff + test çıktısı salt okunur (oku) yeni bir oturuma "
                        "gider; oturum geçmişi ve hafıza kartı gitmez; sonuç BLOCKING / NON-BLOCKING / TESTS MISSING / "
                        "VERDICT: PASS|FAIL (çıkış 0 yalnız PASS)")
    s.add_argument("--spec", metavar="DOSYA", help="--review: tanım dosyası (yoksa görev metni tanımdır)")
    s.add_argument("--diff", metavar="ARALIK",
                   help="--review: git aralığı (ör. HEAD~1, main...HEAD); varsayılan: çalışma ağacı vs HEAD "
                        "(izlenmeyen dosyalar dahil), temizse dalda main...HEAD")
    s.add_argument("--test", metavar="KOMUT", help="--review: önce proje klasöründe çalışacak test komutu; çıktının sonu istemde")
    s.add_argument("--test-output", metavar="DOSYA", help="--review: hazır test çıktısı dosyası")
    s.add_argument("-d", "--dir", metavar="KLASÖR", help="--review: proje (git) klasörü; inceleyici burada çalışır "
                                                       "(varsayılan: --cwd ya da şimdiki)")


def _surum_secenek(s) -> None:
    s.add_argument("--depo", help="durum | ac: kontrol edilecek genel depo adresi (https://...)")


def _senkron_secenek(s) -> None:
    s.add_argument("--sabitle", action="store_true",
                   help="hedef: şimdiki depoyu gönderim hedefi olarak sabitle (yalnız kendi terminalinden)")
    s.add_argument("--ac", action="store_true", help="otomatik: otomatik senkronu AÇ (insan onayıyla)")
    s.add_argument("--kapat", action="store_true", help="otomatik: otomatik senkronu KAPAT (onaysız; kapatmak güvenli)")


def _sync(p) -> None:
    s = p("git", sync.cmd_git, "vault git takibi: init (başlat) | status (bekleyen + son commit'ler) | remote (uzak adres)")
    s.add_argument("op", choices=("init", "status", "remote"))
    s.add_argument("url", nargs="?", help="remote: uzak depo adresi (private olmalı)")
    s.add_argument("--name", default="origin", help="remote: uzak ad (varsayılan: origin)")
    s = p("sync", sync.cmd_sync, "çok cihazlı senkron: getir + birleştir + indeksle; gönderim yalnız terminalden; "
          "ayar: durum | otomatik --ac (insan onayı) | --kapat | hedef [--sabitle]")
    s.add_argument("op", nargs="?", choices=_SENKRON_OP, help="senkron ayarı ve durumu; verilmezse senkron çalışır")
    _senkron_secenek(s)
    s.add_argument("--kontrol", action="store_true", help="yalnız getir ve ne olacağını bildir (birleştirme/push yok)")
    s.add_argument("--remote", help="uzak ad (varsayılan: origin)")
    s.add_argument("--no-push", action="store_true", help="getir/birleştir, gönderme (push)")
    s.add_argument("--otomatik", action="store_true",
                   help="kanca için: onaylıysa (policy.json) TTY olmadan gönderir; private doğrulanır")
    s.add_argument("--gecikme", type=int, default=0, metavar="SN",
                   help="yalnız --otomatik ile: önce SN saniye bekle (kuyruk ucu; kanca aralığı dolunca son commit'ler de gitsin)")
    s.add_argument("--zamanli", action="store_true",
                   help="yönetici zamanlayıcısı için: yalnız dallı modda yönetici cihazda --otomatik çalışır, başka yerde sessiz çıkar")
    s.add_argument("--zamanlayici", choices=("kur", "kaldir", "durum"),
                   help="yöneticinin birleştirme zamanlayıcısı (kur: yalnız terminalden, dallı mod + yönetici)")
    s.add_argument("--aralik", type=int, metavar="DK",
                   help="--zamanlayici kur ile: kaç dakikada bir (5-60, varsayılan 10); yeniden kurmak aralığı değiştirir")
    s = p("guncelleme", sync.cmd_guncelleme,
          "`update` alt işlemlerinin eski adı: durum | kontrol | ac | kapat [--depo URL] | uygula (onaydan sonra pull + update + doctor)")
    s.add_argument("op", nargs="?", default="durum", choices=_SURUM_OP)
    _surum_secenek(s)
    s.add_argument("--oto", action="store_true", help="kontrol: yeni sürümü sormadan kur (arka plan süreci için)")
    s = p("senkron", sync.cmd_senkron, "`sync` alt işlemlerinin eski adı: durum | otomatik --ac (insan onayı) | --kapat | hedef [--sabitle]")
    s.add_argument("op", choices=_SENKRON_OP)
    _senkron_secenek(s)
    s.add_argument("--remote", help="uzak ad (varsayılan: policy'deki/`origin`)")
    s = p("github", sync.cmd_github, "GitHub yedeği: kur (private depo + otomatik senkron) | baglan | durum")
    s.add_argument("op", nargs="?", default="durum", choices=("kur", "baglan", "durum"))
    s.add_argument("slug", nargs="?", help="baglan: sahip/depo")
    s.add_argument("hedef", nargs="?", help="baglan: klon hedefi (varsayılan ~/bellek-vault)")
    s.add_argument("--depo", help="kur: depo adı (varsayılan bellek-vault)")
    s.add_argument("--sahip", help="kur: GitHub kullanıcı/organizasyon (varsayılan: giriş yapan)")
    s.add_argument("--remote", help="kur: uzak ad (varsayılan origin)")
    s.add_argument("--aciklama", help="kur: depo açıklaması")


def _status(p) -> None:
    s = p("status", status.cmd_status, "pano: açık ve çözülen hatalar, öneriler, senkron; geçmiş sayaçlar --detay")
    s.add_argument("--detay", action="store_true", help="geçmiş sayaçları, recall, enjeksiyon ve senkron ayrıntılarını göster")
    s = p("istatistik", status.cmd_istatistik, "model, gerçek efor, kullanım, kota ve model değişim nedenleri (yerel, anonim)")
    s.add_argument("--gun", type=int, default=30, help="son kaç gün (varsayılan 30)")
    s.add_argument("--hepsi", action="store_true", help="tüm kayıtlar")
    s.add_argument("--donem", choices=("gun", "hafta", "ay"), default="hafta", help="dönem kırılımı")
    s = p("backup", status.cmd_backup, "authored içeriği tar.gz + SHA-256 manifest olarak yedekle")
    s.add_argument("--out")
    s = p("canary", status.cmd_canary, "yedeği boş dizine aç, doğrula, 8 spot kontrol (yedek çalışıyor mu)")
    s.add_argument("archive")
    s.add_argument("--target")
    s.add_argument("--self-test", action="store_true")
    s = p("gizlilik", privacy.cmd_gizlilik, "push öncesi kontrol: git'te izlenen sır, mutlak ev yolu, e-posta (salt okunur)")
    s.add_argument("--path", metavar="DIZIN",
                   help="vault yerine verilen git deposunu tara (alt dizin verilirse depo kökü; vault gerekmez)")
    s.add_argument("--gonderilecek", nargs="?", const="", default=None, metavar="UZAK",
                   help="yalnız uzağa henüz gönderilmemiş nesneleri tara (gönderim kapısının taradığı; ad verilmezse varsayılan uzak)")
    s.add_argument("--temizle", action="store_true",
                   help="uzağa gönderilmemiş commit'lerdeki izlenen log/*.jsonl sırlarını [GIZLI] ile maskele (yedek dal tutar)")
    s = p("hata", health.cmd_hata, "bellek iç hataları: liste, goster, bildir (GitHub issue taslağı), cozuldu")
    s.add_argument("op", nargs="?", default="liste", choices=("liste", "goster", "bildir", "cozuldu"))
    s.add_argument("id", nargs="?")
    s.add_argument("--kanit", default="", help="cozuldu git_fail | failopen:<yer>: sorunun düzeldiğini gösteren ölçüm (zorunlu)")
    s.add_argument("--cevrimdisi", action="store_true", help="bildir: aynı hatalı issue için GitHub araması yapma")
    s = p("ders", health.cmd_ders, "ders denetle: ders ↔ kanıt denetimi (salt okunur; eşleme .bellek/ders-esleme.json)")
    s.add_argument("op", choices=("denetle",))
    s.add_argument("--baseline-yaz", action="store_true",
                   help="mevcut kanıtsız+kanıt_kayıp sayısını temel çizgi (.index/ders-baseline.json) olarak kaydet")
    s = p("karar", health.cmd_karar, "karar denetle: bayat karar referansları (salt okunur)")
    s.add_argument("op", choices=("denetle",))
    s = p("gate", permission.cmd_gate, "kapı kararı")
    s.add_argument("target", nargs="?")
    s.add_argument("--axis", default="policy", choices=gate.AXES)


def _devices(p) -> None:
    s = p("is", jobs.cmd_is, "cihazdan cihaza iş: ver | liste | goster | calistir | bitir | reddet | izin")
    s.add_argument("op", nargs="?", default="liste",
                   choices=("ver", "liste", "goster", "calistir", "bitir", "reddet", "izin"))
    s.add_argument("hedef", nargs="?", help="ver: hedef cihaz (ad ya da kimlik) · goster/calistir/bitir/reddet: iş kimliği "
                                            "· izin: kapali|onayli|bellek|serbest")
    _is_parser(s)
    s.add_argument("komut", nargs=argparse.REMAINDER, help="ver: `--` sonrası komut (argv; kabuk yok)")
    s = p("kutu", box.cmd_kutu, "cihazlar arası ajan işi, durum ve onay; SSH'siz, kasanın özel deposu üzerinden: durum | kur | "
                                "es-ekle | es-cikar | izin | proje | ver | iptal | servis-kur | servis-kaldir | calis; botun ve uydu aracısının kullandığı: ilet | gelen | gordu | "
                                "bildirildi | onay-koprusu · cihaz kur: esle-bilgi | esle-kabul")
    s.add_argument("op", nargs="?", default="durum", choices=box.EYLEMLER)
    s.add_argument("hedef", nargs="?", help="es-ekle/es-cikar/ver/ilet/gordu/onay-koprusu: cihaz · iptal/bildirildi: iş "
                                            "kimliği · izin: kapali ya da virgüllü ajan listesi · proje: ad")
    s.add_argument("--anahtar", help="es-ekle: öteki cihazın kutu anahtarı (`bellek kutu kur` yazar) · ver/ilet/gordu: "
                                     "yineleme anahtarı (aynı anahtarla ikinci iş açılmaz)")
    s.add_argument("--is-al", action="store_true", help="es-ekle: o cihazdan ajan işi kabul et")
    s.add_argument("--ajan", help="ver: claude | codex | opencode | agy")
    s.add_argument("--proje", help="ver: alan cihazda izinli proje adı (verilmezse iş salt okunurdur)")
    s.add_argument("--baslik", help="ver: kısa ad")
    s.add_argument("--metin", help="ver/ilet: iş metni ya da ileti JSON'u; `-` standart girdiden okur")
    s.add_argument("--sure", help="ver: geçerlilik (varsayılan 24 saat; ör. 12, 3g)")
    s.add_argument("--devam", help="ver: önceki işin kimliği; onun dalından sürer (çakışma çözmek için)")
    s.add_argument("--durum", help="bildirildi: kullanıcıya söylenen durum")
    s.add_argument("--yol", help="proje: klasör (tam yol)")
    s.add_argument("--dal", help="proje: hedef dal (varsayılan main)")
    s.add_argument("--uzak", help="proje: klasör yoksa klonlanacak özel depo adresi")
    s.add_argument("--test", help="proje: test komutu (kabuk yok; ör. \"python3 -m unittest\")")
    s.add_argument("--gonder", action="store_true", help="proje: iş dalı uzağa gönderilebilir")
    s.add_argument("--birlestir", action="store_true", help="proje: test geçince hedef dala alınabilir (--test ister)")
    s.add_argument("--cikar", action="store_true", help="proje: izni kaldır")
    s = p("cihaz", devices.cmd_cihaz, "çok cihazlı bellek: durum | tanit | liste | ad | cikar | yonetici-ol | mod | ozel | kur (yeni cihazı "
                                      "SSH ile, tek onayla kur) | fark (bu cihazda olup ötekinde olmayanlar ve nedenleri) | parola (numaralı menü) | parola-ekle | "
                                      "parola-sil | parola-iptal | parola-durum | parola-yedek | parola-geri (öteki cihazların "
                                      "parolası anahtar kasasında; ajan göremez) | parola-hedef ve parola-uzak (Telegram botu için)")
    s.add_argument("op", nargs="?", default="durum",
                   choices=("durum", "tanit", "liste", "ad", "cikar", "yonetici-ol", "mod", "ozel", "kur", "fark", *devices.PAROLA_ISLERI))
    s.add_argument("deger", nargs="?", help="ad: yeni ad · cikar: ad ya da kimlik · mod: tek-dal|dalli · ozel: ac|kapat · kur: kullanıcı@adres · "
                                             "parola-ekle/-sil/-iptal/-geri: cihaz adı · parola-yedek: ac|kapat")
    s.add_argument("--hedef", metavar="KULLANICI@ADRES", help="parola-ekle: cihazdaki sudo yetkili hesap")
    s.add_argument("--islem", action="append", metavar="AD", help="parola-ekle: yalnız bu işlemlere izin ver (yinelenebilir; varsayılan: yeni kayıtta hepsi, yenilemede kayıttaki; `hepsi` genişletir)")
    s.add_argument("--ad", help="tanit/ad: cihaz adı (harf/rakam ile başlar; harf, rakam, . _ - ; en çok 32)")
    s.add_argument("--kimlik", help="kur: SSH özel anahtarı (varsayılan ~/.ssh/id_ed25519_bellek ya da id_ed25519)")
    s.add_argument("--port", type=int, default=22, help="kur, parola-ekle: SSH kapısı")
    s.add_argument("--ajanlar", help="kur: bu cihazdan iş kabul edecek ajanlar (virgülle; varsayılan hepsi)")
    s.add_argument("--dar", action="store_true", help="kur: ana cihazla aynı yetki verilmez; yalnız claude, projesiz iş salt okunur, proje yok")
    s.add_argument("--is-izin", choices=("kapali", "onayli", "bellek", "serbest"), help="kur: doğrudan komut izni (varsayılan: bu cihazdaki)")
    s.add_argument("--hesap", action="append", metavar="PROGRAM=EPOSTA", help="kur: girilecek hesap (varsayılan: bu cihazdaki)")
    s.add_argument("--hesapsiz", action="store_true", help="kur: hesap girişlerini atla")
    s.add_argument("--kasa", help="kur: kasanın adresi (varsayılan: bu kasanın uzak deposu)")
    s.add_argument("--geri-al", action="store_true", help="kur: yarım kalan kurulumun eklediklerini kaldır (onay ister)")
    s.add_argument("--plan", action="store_true", help="kur: yalnız planı göster; hiçbir şey değiştirmez")
    s.add_argument("--surekli-acik", action="store_true", help="tanit: bu cihaz sürekli açık (yönetici adayı)")
