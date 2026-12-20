"""İnce CLI: argüman ayrıştırır, kütüphaneyi çağırır, çıktıyı biçimler. İş mantığı YOK.

Çıkış kodları: 0 tamam · 1 hata · 2 kullanım/ön koşul (eksik argüman, reddedilen girdi) · 3 kayıt reddedildi · 75 kilit meşgul.
"""

from __future__ import annotations

import argparse
import os
import sys

from . import _io, index
from .locking import LockBusy

# Eski Python çağıranları için ortak girişler ve komut işleyicileri burada da erişilebilir.
from .commands import context
from .commands.context import (
    AGENT_ENV as AGENT_ENV, AGENT_PROCS as AGENT_PROCS, DEFAULT_VAULT_NAME as DEFAULT_VAULT_NAME, EXIT_LOCK,
    EXIT_REJECTED as EXIT_REJECTED, LEGACY_VAULT_NAME as LEGACY_VAULT_NAME,
    PROJECTS_DIR_NAME as PROJECTS_DIR_NAME, _insan_onayi as _insan_onayi, _agent_env as _agent_env,
    RUN_AGENT_ENV as RUN_AGENT_ENV, RUN_PTY as RUN_PTY, TTY_AGENT_PROCS as TTY_AGENT_PROCS,
    _agent_ancestor as _agent_ancestor, _interactive_human as _interactive_human,
    _opencode_user_shell as _opencode_user_shell, _proc_info as _proc_info, find_vault as find_vault,
    projects_dir as projects_dir, utcnow as utcnow,
)
from .commands.commit import cmd_commit as cmd_commit
from .commands.delegation import (
    _devret_review as _devret_review, cmd_devret as cmd_devret, cmd_zamanla as cmd_zamanla,
)
from .commands.devices import (
    _cihaz_onay as _cihaz_onay, _cihaz_yedek_oto as _cihaz_yedek_oto, cmd_cihaz as cmd_cihaz,
)
from .commands.extensions import (
    _mcp_yardimci, cmd_extra as cmd_extra, cmd_openchamber as cmd_openchamber, cmd_ortak as cmd_ortak,
    cmd_skill as cmd_skill,
)
from .commands.health import (
    cmd_ders as cmd_ders, cmd_doctor as cmd_doctor, cmd_hata as cmd_hata, cmd_karar as cmd_karar,
)
from .commands.jobs import cmd_is as cmd_is
from .commands.nightly import (
    _night_llm as _night_llm, cmd_gece as cmd_gece, cmd_night as cmd_night,
    doktorbakim_kalan as doktorbakim_kalan,
)
from .commands.parser import (
    KOMUT_GRUPLARI as KOMUT_GRUPLARI, _KOMUT_YARDIM as _KOMUT_YARDIM, _tum_yardim as _tum_yardim, build_parser,
)
from .commands.permission import (
    _uzak_onay_sohbet_sec as _uzak_onay_sohbet_sec, cmd_gate as cmd_gate, cmd_iste as cmd_iste,
    cmd_otonom as cmd_otonom, cmd_uzak_onay as cmd_uzak_onay, cmd_yetki as cmd_yetki,
)
from .commands.privacy import cmd_gizlilik as cmd_gizlilik
from .commands.proposals import cmd_proposals as cmd_proposals
from .commands.query import (
    cmd_card as cmd_card, cmd_index as cmd_index, cmd_prefs as cmd_prefs, cmd_recall as cmd_recall,
    cmd_recap as cmd_recap, cmd_show as cmd_show,
)
from .commands.records import (
    _similar_note as _similar_note, cmd_forget as cmd_forget, cmd_init as cmd_init, cmd_konu as cmd_konu,
    cmd_write as cmd_write,
)
from .commands.setup import (
    _setup_otonom as _setup_otonom, _setup_projects as _setup_projects, _setup_sihirbaz as _setup_sihirbaz,
    cmd_install as cmd_install, cmd_setup as cmd_setup,
)
from .commands.status import (
    cmd_backup as cmd_backup, cmd_canary as cmd_canary, cmd_istatistik as cmd_istatistik,
    cmd_status as cmd_status,
)
from .commands.sync import (
    _onay_al as _onay_al, _onay_metin as _onay_metin, cmd_git as cmd_git, cmd_github as cmd_github,
    cmd_guncelleme as cmd_guncelleme, cmd_senkron as cmd_senkron, cmd_sync as cmd_sync,
    senkron_durum as senkron_durum,
)
from .commands.tasks import cmd_projects as cmd_projects, cmd_task as cmd_task
from .commands.update import (
    _katalog_oto_tazele as _katalog_oto_tazele, _update_openchamber as _update_openchamber,
    cmd_rollback as cmd_rollback, cmd_update as cmd_update,
)
from .commands.vectors import cmd_vektor as cmd_vektor


# `show` burada değil: çoklu getirmede her kimlik kendi içinde çözülür, biri belirsizse ötekiler yine gelir (S-89).
_ID_CMDS = ("dispute", "archive", "restore", "unut", "advise")


def _resolve_short_ids(args) -> int | None:
    """S-88: kimlik alan komutlarda kısa kimliği (`@xxxx`) tam kimliğe çevirir. Tam kimliğe dokunulmaz,
    indeks açılmaz. Eşleşme yoksa ya da birden çoksa komut ÇALIŞMAZ (tahmin yok); dönüş: çıkış kodu ya da None."""
    from . import kisaid
    slots = []
    if args.cmd in _ID_CMDS or (args.cmd == "task" and args.op in ("done", "set")):
        slots.append("id")
    if args.cmd == "write" and args.supersedes:
        slots.append("supersedes")
    if args.cmd == "konu" and args.op == "ata" and args.ids:
        slots.append("ids")  # kartta görünen `[@xxxx]` ile konu atanabilsin
    vals = [v for k in slots for v in (getattr(args, k) if isinstance(getattr(args, k), list) else [getattr(args, k)])]
    if not any(kisaid.is_short(v) for v in vals):
        return None
    conn = index.connect(context.find_vault(args.vault))
    try:
        for k in slots:
            cur = getattr(args, k)
            if isinstance(cur, list):
                setattr(args, k, [kisaid.resolve(conn, v) for v in cur])
            else:
                setattr(args, k, kisaid.resolve(conn, cur))
    except kisaid.AmbiguousId as e:
        print(f"bellek: {e}; daha uzun kısa kimlik ya da tam kimlik ver", file=sys.stderr)
        return 1
    except KeyError as e:
        print(f"bellek: bilinmeyen kısa kimlik: {e.args[0]}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    if args.cmd == "task":
        args.text_or_id = args.id
    return None


def extra_parsers() -> dict[str, argparse.ArgumentParser]:
    """`main()` içinde `build_parser()` öncesi yönlendirilen ek alt komutların ayrıştırıcıları."""
    from .hosts import hook
    return {"hook": hook.build_parser()}


# Kaldırılan komutlar (S-160): çağıran betik ya da ajan durmasın; bilgi verilir, hiçbir şey yapılmaz, çıkış 0.
KALDIRILAN_KOMUTLAR = {
    "pin": ("0.105.0", "PIN kurmak gerekmez: ekranda ya da Telegram'da gelen rastgele 4 haneli kod. Eski kurulum kaldıysa "
                       "`./bellek doctor` kaldırma komutunu söyler"),
    "kasa": "kasa olduğu yerde çalışır; taşıma gerekmez",
    "sistem": "vektör durumu için `./bellek vektor durum`",
    "serve": "yerel sunucu yok; vektör sunucusu için `./bellek vektor serve`",
    "import-vault": "kayıt eklemek için `./bellek write`",
    "backfill": "oturum özetleri tur sonunda kendiliğinden yazılır",
    "advise": "ikinci görüş için `./bellek devret --review`",
    "kullanim": ("0.106.0", "kayıtların karta girip girmediğini `./bellek doctor` ve `./bellek status` gösterir"),
    "github-yaz": ("0.106.0", "aynı iş için `./bellek iste --neden \"<neden>\" -- <komut>`"),
    "zincir": ("0.107.0", "uzun süpersede zincirlerini gece turu kendiliğinden tek tarihçe kenarına indirir"),
    "receipt": ("0.107.0", "iş sonucu için `./bellek write --kind episode --text \"<sonuç>\"`; kayıt yazılmayan oturumun "
                           "özeti kendiliğinden yazılır"),
    "views": ("0.107.0", "current/ görünümleri her tur sonunda kendiliğinden üretilir"),
    "export": ("0.107.0", "kayıtlar notes/ altında düz Markdown; yedek için `./bellek backup`"),
    "ses": ("0.106.0", "seslendirme artık `ses` ek paketidir (`./bellek extra goster ses`); kurulu sunucu çalışmaya "
                       "devam eder"),
}
KALDIRILAN_ALT = {
    ("ders", "sina"): "ders denetimi için `./bellek ders denetle`",
    ("skill", "denetle"): "skill dosyalarını üretmek için `./bellek skill`",
    ("karar", "sina"): "ikinci görüş için `./bellek devret --review`; bayat kararlar için `./bellek karar denetle`",
}
KALDIRILAN_SECENEKLER = {"--sistem-kontrol": (1, "0.104.0"), "--global": (0, "0.107.0"), "--no-global": (0, "0.107.0"),
                         "--bekle": (0, "0.107.0"), "--golge": (0, "0.108.0"), "--gun": (1, "0.108.0"),
                         "--pin": (0, "0.108.0")}
# seçenek: (ardından gelen değer sayısı, kaldırıldığı sürüm)


def _kaldirilan(argv: list[str]) -> tuple[list[str], int | None]:
    """Kaldırılan komutu ya da seçeneği yakala: ileti ver, işi durdurma (S-160)."""
    if not argv:
        return argv, None
    cmd = argv[0]
    alt = argv[1] if len(argv) > 1 else None
    yerine = KALDIRILAN_ALT.get((cmd, alt)) if alt else None
    ad = f"{cmd} {alt}" if yerine else cmd
    yerine = yerine or KALDIRILAN_KOMUTLAR.get(cmd)
    if yerine:
        surum, yerine = yerine if isinstance(yerine, tuple) else ("0.104.0", yerine)
        print(f"bellek: `{ad}` {surum}'da kaldırıldı, hiçbir şey yapılmadı; {yerine}", file=sys.stderr)
        return argv, 0
    kalan, i = [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--":  # sonrası çalıştırılacak komuttur (`bellek iste -- …`): ona dokunulmaz
            kalan.extend(argv[i:])
            break
        ad = a.split("=", 1)[0]
        if ad in KALDIRILAN_SECENEKLER:
            n, surum = KALDIRILAN_SECENEKLER[ad]
            print(f"bellek: `{ad}` {surum}'da kaldırıldı, yok sayıldı", file=sys.stderr)
            i += 1 if "=" in a else 1 + n
            continue
        kalan.append(a)
        i += 1
    return kalan, None


def _komut_oner(argv: list[str], parser: argparse.ArgumentParser) -> None:
    """Bilinmeyen komutta en yakın komutu öner (yazım hatası); argparse hatası yine çıkar."""
    if not argv or argv[0].startswith("-"):
        return
    import difflib
    komutlar = [a for act in parser._actions if isinstance(act, argparse._SubParsersAction) for a in act.choices]
    if argv[0] in komutlar:
        return
    yakin = difflib.get_close_matches(argv[0], komutlar, n=1, cutoff=0.6)
    if yakin:
        print(f"bellek: `{argv[0]}` diye bir komut yok; bunu mu demek istediniz: `./bellek {yakin[0]}`",
              file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    _io.utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    argv, rc = _kaldirilan(argv)
    if rc is not None:
        return rc
    if argv and argv[0] == "hook":
        from .hosts import hook  # BELLEK_KANCA=0 denetimi hook.handle'da: PreToolUse kapısı onunla kapanmaz (G-03)
        return hook.main(argv[1:])
    if argv and argv[0] in ("mcp-kopru", "mcp-baslik"):
        return _mcp_yardimci(argv[0], argv[1:])
    parser = build_parser()
    _komut_oner(argv, parser)
    args = parser.parse_args(argv)
    if args.cmd == "task":
        if args.op == "add":
            args.text = args.text_or_id
        elif args.op in ("done", "set"):
            args.id = args.text_or_id
        if args.op != "list" and not args.text_or_id:
            build_parser().error(f"task {args.op}: {'metin' if args.op == 'add' else 'kayıt kimliği'} gerekli")
    if args.cmd == "projects" and args.op == "add" and not args.id:
        build_parser().error("projects add: proje kimliği gerekli")
    try:
        rc = _resolve_short_ids(args)
        if rc is not None:
            return rc
        return args.fn(args)
    except LockBusy:
        print("bellek: yazma kilidi meşgul (exit 75)", file=sys.stderr)
        return EXIT_LOCK
    except KeyError as e:
        print(f"bellek: bulunamadı: {e}", file=sys.stderr)
        return 1
    except BrokenPipeError:  # `bellek recap | head`: okuyan erken kapandı; ileti yok, çıkışta yeniden patlamasın
        try:
            devnull = os.open(os.devnull, os.O_WRONLY | _io.O_BINARY)
            os.dup2(devnull, sys.stdout.fileno())
        except (OSError, ValueError):
            pass
        return 141
    except (OSError, ValueError) as e:  # eksik dosya, bozuk JSON/frontmatter, doğrulama hatası: yığın izi değil ileti
        print(f"bellek: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001 — beklenmeyen iç hata (S-100): kaydedilir, ajan çözmeyi dener / kullanıcı bildirir
        try:
            from . import hatarapor
            try:
                root = context.find_vault(getattr(args, "vault", None))
            except (SystemExit, Exception):  # noqa: BLE001 — vault bulunamadı: kayıtsız, ileti yine basılır
                root = None
            hid = hatarapor.kaydet(root, context.utcnow(), f"cli/{args.cmd}", e)
            print(f"bellek: beklenmeyen iç hata: {type(e).__name__}: {hatarapor.temizle(str(e), root)[:300]}",
                  file=sys.stderr)
            if hid:
                print(f"bellek: kaydedildi {hid} — ayrıntı `./bellek hata goster {hid}`, bildirmek "
                      f"`./bellek hata bildir {hid}`", file=sys.stderr)
                print(hatarapor.ajan_notu(hid), file=sys.stderr)
        except Exception:  # noqa: BLE001 — kayıt yolu da bozuk: yine yığın izi değil, tek satır
            print(f"bellek: beklenmeyen iç hata: {type(e).__name__}", file=sys.stderr)
        return 70
