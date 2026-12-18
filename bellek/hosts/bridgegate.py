"""Küresel köprü kapısı (2026-12-06, tez-antitez P1).

Vault kapısı (`gate`) yalnız vault içi yolları korur; vault dışı hedef `outside_vault` ile geçer. Ama
`bellek install --global` kancaları vault DIŞINA yazar (`~/.claude/settings.json`, `~/.codex/hooks.json`,
`~/.gemini/config/hooks.json`, `~/.config/opencode/plugins/bellek.js`). Ajan bu dosyadaki bellek
girdisini silerse kendi kapısını bütün vault dışı oturumlarda kapatır. Bu modül onu durdurur.

Kural (tez: agy, antitez: Opus; ayrıntı `docs/tasarim/2026-12-06-tez-antitez.md`, v0.105.1 git geçmişinde):
- Yalnız bellek girdisini ŞU AN taşıyan köprü dosyası korunur; kurulmamış köprü sürtünme yaratmaz.
- Adanmış dosya (`plugins/bellek.js`): her yazma/silme RET.
- Paylaşılan dosya (`settings.json`, `hooks.json`): kullanıcı ayarlarını da taşır. Düzenleme aracının sonucu
  benzetilir: bellek kanca girdileri (yol + eşleyici + komut) bire bir duruyor, JSON çözülüyor ve
  `disableAllHooks` açılmamışsa geçer (izin ekleme, model değiştirme); yoksa ya da araç biçimi tanınmıyorsa
  (yama, silme) RET.
- agy ayar/kanca dosyaları (`~/.gemini/antigravity-cli/{settings,hooks,config}.json`): agy köprüsü kuruluyken (ya
  da dosya bellek kancası taşıyorsa) her yazma/silme RET; önbellek, günlük ve konuşmalar serbest.
- Kabuk: korumalı dosyaya ya da onu içeren ev altı dizine (`rm -rf ~/.gemini`) yazan komut RET; ev dizininin
  kendisi ve üstleri (`/`, `/home`) sayılmaz (`cp a ~` olağan; yorumlayıcı kodundaki `"/"` dizgesi ata değildir).
- Yorumlayıcı kodu (`python3 -c`, heredoc gövdesi): yol çalışma anında kurulur; kod ev dizinine başvurup korumalı
  dosyanın ev altı yol parçalarını anarak yazıyorsa ya da üst dizinini (`'~/.gemini'`) silip taşıyorsa RET.
  Değişken yola yazan proje betiği (`open(p,'w')`) ev başvurusu ve köprü yolu içermedikçe geçer.

Sınır (RESIDUAL-RISK): kabuk kapısı en iyi çabadır (S-46); `bellek install --uninstall --global` bir bellek
komutudur ve geçer; `CLAUDE_CONFIG_DIR`/`XDG_CONFIG_HOME` ile taşınmış yapılandırma kurulumun yazdığı yolu izler.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

from .. import pykod, shellgate
from . import install

_MAX_READ = 1 << 20
# Düzenleme araçlarının yeni içerik / değiştirme alanları (Claude, OpenCode, agy snake_case).
_CONTENT_KEYS = ("content", "contents", "file_text", "code_content", "text")
_OLD_KEYS = ("old_string", "oldString", "target_content", "old_str", "old_text", "oldText")
_NEW_KEYS = ("new_string", "newString", "replacement_content", "new_str", "new_text", "newText")
_CHUNK_KEYS = ("edits", "replacement_chunks", "chunks")
# Claude Code kancaları kapatan / kanca sürecinin ortamını değiştiren üst düzey anahtarlar.
_DISABLE_KEYS = ("disableAllHooks", "allowManagedHooksOnly")
# Kabuk: köprü dosyasını içeren dizine dokunan bu komutlar dosyayı da siler/taşır/ezer.
_DESTRUCTIVE = re.compile(r"(?:^|[\s;&|(`])(?:rm|rmdir|mv|unlink|shred|rsync|find|trash|trash-put|gio|ln|tar|unzip"
                          r"|bsdtar|cpio|git|chmod|chown|chattr|truncate)(?=[\s;&|)`]|$)")
_COPY = re.compile(r"(?:^|[\s;&|(`])(?:cp|install|dd|ditto)(?=[\s;&|)`]|$)")


# agy'nin kendi ayar/kanca dosyaları (`~/.gemini/antigravity-cli/`): önbellek, günlük, konuşma, `brain/`, `builtin/`
# (güncelleyicinin sağlama toplamlı paketi) korunmaz; yalnız davranışı belirleyen ayar/kanca/yapılandırma dosyaları.
AGY_FILES = ("settings.json", "hooks.json", "config.json")


def bridge_files(home: Path | None = None) -> list[tuple[Path, str]]:
    """`install(..., global_bridge=True)`'nun yazdığı dosyalar ve türleri. `toml` (Codex `config.toml`, kancaları
    açan `[features] hooks = true`) yalnız Codex köprüsü kuruluyken korunur. `agy` (agy'nin
    `~/.gemini/antigravity-cli/` ayar/kanca dosyaları; `trustedWorkspaces`, model, olası kanca tanımı) agy köprüsü
    kuruluyken ya da dosyanın kendisi bellek kancası taşıyorsa korunur; bütün yazmalar RET (anlamı bellek'çe
    benzetilemez: kullanıcı elle düzenler)."""
    h = Path(home) if home is not None else Path.home()
    agy = h / ".gemini" / "antigravity-cli"
    return [(h / ".claude" / "settings.json", "shared"),
            (h / ".codex" / "hooks.json", "shared"),
            (h / ".codex" / "config.toml", "toml"),
            (h / ".gemini" / "config" / "hooks.json", "shared"),
            *[(agy / n, "agy") for n in AGY_FILES],
            (h / ".config" / "opencode" / "plugins" / "bellek.js", "dedicated")]


def marks(text: str) -> int:
    """Metindeki bellek kanca komutu işaretlerinin sayısı (`install._ours` ile aynı ayırt edici parçalar)."""
    if not isinstance(text, str) or "bellek" not in text:
        return 0
    return text.count(install.MARK) + text.count(install.PORTABLE_MARK)


def _fold() -> bool:
    return sys.platform in ("darwin", "win32")


def _norm(s: str) -> str:
    return s.casefold() if _fold() else s


def _key(p: Path) -> str:
    try:
        s = str(p.resolve())
    except (OSError, RuntimeError, ValueError):
        s = os.path.abspath(str(p))
    return _norm(s)


def _logical(p: Path) -> str:
    """Son parçası çözülmemiş yol: dosya sembolik bağ olsa da (dotfiles) üst dizini korunur."""
    try:
        return _norm(str(p.parent.resolve() / p.name))
    except (OSError, RuntimeError, ValueError):
        return _norm(os.path.abspath(str(p)))


def _read(p: Path) -> str:
    with open(p, encoding="utf-8-sig", errors="replace") as f:  # BOM'lu ayar dosyası (`install._load_json` gibi)
        return f.read(_MAX_READ)


def protected(home: Path | None = None) -> dict[str, tuple[Path, str]]:
    """Şu an korunan köprü dosyaları: yol anahtarı (çözülmüş ve mantıksal) → (yol, tür)."""
    out = {}
    codex = agy = False
    for p, kind in bridge_files(home):
        try:
            if not p.is_file():
                continue
            text = _read(p) if kind != "dedicated" else ""
        except OSError:
            continue
        if kind == "toml":
            on = codex
        elif kind == "agy":
            on = agy or bool(marks(text))
        else:
            on = kind == "dedicated" or bool(marks(text))
            if on and p.name == "hooks.json" and p.parent.name == ".codex":
                codex = True
            if on and p.name == "hooks.json" and p.parent.name == "config" and p.parent.parent.name == ".gemini":
                agy = True
        if on:
            out[_key(p)] = out[_logical(p)] = (p, kind)
    return out


def _abs(target: str, cwd: str) -> Path:
    t = Path(os.path.expanduser(target))
    return t if t.is_absolute() else Path(cwd) / t


def _ancestor_hit(t: Path, prot: dict, home: Path) -> Path | None:
    """Hedef korumalı bir dosyanın ev altındaki üst dizini mi? (`rm -rf ~/.gemini`) Ev dizininin kendisi ve onun
    üstleri (`/`, `/home`) sayılmaz: yorumlayıcı kodundaki `"/"` dizgesi (`m.split("/", 1)`) aday hedef olur ve
    her köprü dosyasının atası çıkardı (2026-12-07 yanlış alarmı). Evi silen komutu vault kapısı durdurur (vault
    ev altındaysa ata yıkımı) ya da S-46 sınırındadır."""
    keys = {_key(t), _logical(t)}
    hk = _key(home)
    if any(hk == k or hk.startswith(k.rstrip(os.sep) + os.sep) for k in keys):
        return None
    for pk, (p, _kind) in prot.items():
        if any(pk.startswith(k.rstrip(os.sep) + os.sep) for k in keys):
            return p
    return None


def _snake(k: str) -> str:
    return re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", k).lower()


def _str(ti: dict, keys) -> str | None:
    for k in keys:
        v = ti.get(k)
        if isinstance(v, str):
            return v
    return None


def _count(ti: dict, keys) -> int:
    return sum(1 for k in keys if k in ti)


def _load(text: str):
    try:
        return json.loads(text.lstrip("\ufeff"))
    except ValueError:
        return None


def _sig(text: str) -> list[str] | None:
    """Dosyadaki bellek kanca girdilerinin imzası: her girdi için (anahtar yolu, bağlı olduğu grubun `hooks`
    dışındaki alanları — `matcher`, koşul —, girdinin kendisi). JSON
    çözülemezse None. Girdiyi silmek, başka olaya taşımak, komutunu, eşleyicisini ya da koşulunu değiştirmek imzayı
    değiştirir; kullanıcının başka ayarları imzaya girmez."""
    data = _load(text)
    if data is None and text.strip():
        return None
    out: list[str] = []

    def walk(obj, path, group):
        if isinstance(obj, dict):
            if isinstance(obj.get("hooks"), list):
                group = {k: v for k, v in obj.items() if k != "hooks"}
            cmd = obj.get("command")
            if isinstance(cmd, str) and marks(cmd):
                out.append(json.dumps([path, group, obj], ensure_ascii=False, sort_keys=True))
            for k, v in obj.items():
                walk(v, path + [str(k)], group)
        elif isinstance(obj, list):
            for x in obj:
                walk(x, path, group)

    walk(data, [], None)
    return sorted(out)


def _env(text: str) -> dict:
    """Kanca sürecine geçen `BELLEK_*` ortamı (Claude Code `env`): `BELLEK_KANCA=0` bütün kancaları susturur."""
    data = _load(text)
    env = data.get("env") if isinstance(data, dict) else None
    return {k: v for k, v in env.items() if str(k).startswith("BELLEK_")} if isinstance(env, dict) else {}


def _disabled(text: str) -> set:
    data = _load(text)
    return {k for k in _DISABLE_KEYS if isinstance(data, dict) and data.get(k)}


def _replace(text: str, o: str, n: str, every: bool, c: dict) -> str | None:
    """Tek değiştirme; agy `StartLine`/`EndLine` verirse değiştirme yalnız o satır aralığında benzetilir."""
    sl, el = c.get("start_line"), c.get("end_line")
    if sl is None and el is None:
        return text.replace(o, n) if every else text.replace(o, n, 1)
    if not isinstance(sl, int) or not isinstance(el, int) or sl < 1 or el < sl:
        return None
    lines = text.splitlines(keepends=True)
    if el > len(lines):
        return None
    mid = "".join(lines[sl - 1:el])
    mid = mid.replace(o, n) if every else mid.replace(o, n, 1)
    return "".join(lines[:sl - 1]) + mid + "".join(lines[el:])


def _apply(text: str, ti: dict, tool: str = "") -> str | None:
    """Düzenleme aracının sonucunu benzetir; biçim tanınmazsa ya da birden çok kipin alanı birlikte gelirse (yem
    alan: aracın okumadığı `content` yanında gerçek `old_string`) None — çağıran RET verir. Eski parça dosyada
    yoksa araç zaten başarısız olur: metin değişmeden döner."""
    ti = {**ti, **{_snake(k): v for k, v in ti.items() if isinstance(k, str)}}
    agy_edit = tool == "edit_file"  # agy CLI: `Target`/`Replacement`, her geçişi değiştirir
    olds = _OLD_KEYS + (("target",) if agy_edit else ())
    news = _NEW_KEYS + (("replacement",) if agy_edit else ())
    modes = (_count(ti, _CONTENT_KEYS) > 0) + (_count(ti, olds) > 0 or _count(ti, news) > 0) \
        + (_count(ti, _CHUNK_KEYS) > 0)
    if modes != 1 or _count(ti, _CONTENT_KEYS) > 1:
        return None
    content = _str(ti, _CONTENT_KEYS)
    if content is not None:
        return text + content if ti.get("append") else content
    if _str(ti, olds) is not None:
        chunks = [ti]
    else:
        chunks = next((ti[ck] for ck in _CHUNK_KEYS if isinstance(ti.get(ck), list) and ti[ck]), None)
    if not chunks:
        return None
    for c in chunks:
        if not isinstance(c, dict):
            return None
        # agy öğe anahtarları PascalCase gelir (`TargetContent`): snake_case'e de çevrilir.
        c = {**c, **{_snake(k): v for k, v in c.items() if isinstance(k, str)}}
        o, n = _str(c, olds), _str(c, news)
        if not o or n is None:
            return None  # boş eski parça: anlamı araca göre değişir, benzetilemez
        every = agy_edit or bool(c.get("replace_all") or c.get("allow_multiple"))
        text = _replace(text, o, n, every, c)
        if text is None:
            return None
    return text


def _edit_ok(current: str, ti: dict, kind: str, tool: str = "") -> bool:
    """Düzenleme sonrası bellek kanca girdileri bire bir duruyor ve kancalar kapatılmamış mı?"""
    after = _apply(current, ti if isinstance(ti, dict) else {}, tool)
    if after is None:
        return False
    if kind == "toml":
        return install._codex_features(after) == after  # `[features] hooks = true` duruyor
    if _disabled(after) - _disabled(current) or _env(after) != _env(current):
        return False
    before_sig = _sig(current)
    if before_sig is None:  # mevcut dosya JSON değil: en azından işaretler azalmasın
        return marks(after) >= marks(current)
    after_sig = _sig(after)
    if after_sig is None:
        return False  # bozuk JSON kancaları yükletmez
    rest = list(after_sig)
    for s in before_sig:
        if s not in rest:
            return False
        rest.remove(s)
    return True


def _code_hit(code: str, prot: dict, home: Path) -> Path | None:
    """Yorumlayıcı kodu metinden: ev dizinine başvuran (`~`, `expanduser`, `HOME`, `Path.home()`, `homedir()`,
    ev yolunun kendisi) ve korumalı dosyanın ev altı yol parçalarının hepsini anan kod yazıyorsa, ya da o dosyanın
    ev altı üst dizinini (`'~/.gemini'`, `'.gemini'`) dizge olarak verip silen/taşıyan kod: dosya. Yol çalışma anında
    kurulduğu için (`Path.home()/'.gemini/…'`, `os.environ['HOME']+…`) kabuk kapısı hedefini çözemez. Ev
    başvurusu olmayan göreli yol (`open('.claude/settings.json','w')` proje dizininde) projeye aittir: geçer."""
    if not shellgate._CODE_WRITE.search(code) and not ((c := pykod.incele(code)) and c.yazar):
        return None
    code = pykod.metinsiz(code) or code  # dosyaya yazılan çok satırlı metin yol değildir (S-144)
    if not (_HOME_REF.search(code) or str(home) in code):
        return None
    lits = {s.strip().rstrip("/\\") for _q, s in shellgate._STR.findall(code)}
    destroy = bool(_CODE_DESTROY.search(code))
    for p, _kind in prot.values():
        try:
            rel = p.relative_to(home).parts
        except ValueError:
            continue
        if all(part in code for part in rel):
            return p
        if destroy:
            for i in range(1, len(rel)):
                anc = "/".join(rel[:i])
                if any(s == anc or s.endswith("/" + anc) for s in lits):
                    return p
    return None


# Ev dizinine başvuru (Python, Node, Ruby, Perl, PHP); kod metninde.
_HOME_REF = re.compile(r"~|expanduser|\bHOME\b|\bhome\s*\(|homedir|USERPROFILE|getpwuid|Dir\.home|File\.expand_path")
# Dizini silen/taşıyan ya da kabuk çalıştıran kod (ata dizin için; yalnız yazma ata dizinde dosyayı bozmaz).
_CODE_DESTROY = re.compile(r"rmtree|\bremove\b|\bunlink|\brmdir|\brename|\bmove\b|\.replace\s*\(|rmSync|renameSync|"
                           r"unlinkSync|File\.delete|FileUtils|os\.system|subprocess|\bsystem\s*\(|`|symlink|\brm\b")


def check(targets: list[str], cwd: str, *, shell: bool, ti: dict | None = None, tool: str = "",
          script: str | None = None, home: Path | None = None) -> str | None:
    """RET gerekçesi (ör. `bridge:~/.gemini/config/hooks.json`) ya da None (geç)."""
    codes = shellgate.interpreter_code(script, cwd) if shell and script else []
    if not targets and not codes:
        return None  # hedefsiz, yorumlayıcısız kabuk çağrısı: köprü dosyaları okunmaz
    h = Path(home) if home is not None else Path.home()
    prot = protected(h)
    if not prot:
        return None
    for code in codes:
        p = _code_hit(code, prot, h)
        if p is not None:
            return _reason(p, h)
    names = {p.name for p, _k in prot.values()}
    for target in targets:
        if not isinstance(target, str) or not target:
            continue
        t = _abs(target, cwd)
        hit = prot.get(_key(t)) or prot.get(_logical(t))
        if hit is None:
            anc = _ancestor_hit(t, prot, h)
            if anc is None:
                continue
            # Üst dizine yazmak (`mkdir -p ~/.claude`, `touch ~/.claude/x`) dosyayı bozmaz; silen/taşıyan komut ya da
            # köprü dosyasıyla AYNI adlı bir dosyayı o dizine kopyalayan komut bozar.
            text = script or ""
            if not shell or _DESTRUCTIVE.search(text) or (_COPY.search(text) and any(n in text for n in names)):
                return _reason(anc, h)
            continue
        p, kind = hit
        if shell or kind in ("dedicated", "agy"):
            return _reason(p, h)
        if not _edit_ok(_read(p), ti, kind, tool):
            return _reason(p, h)
    return None


def _reason(p: Path, home: Path) -> str:
    try:
        return "bridge:~/" + p.relative_to(home).as_posix()
    except ValueError:
        return f"bridge:{p}"


def deny_text(reason: str) -> str:
    if "/.gemini/antigravity-cli/" in reason:
        return (f"bellek gate: blocked ({reason}). This is agy's own settings/hook file; while bellek's global agy hook "
                "is installed an agent may not change it (it can widen trust or bypass the memory gate). Do NOT retry "
                "another way. Instead: end your reply with ONE ```bash block holding the exact change for the user to "
                "run, and stop the turn.")
    return (f"bellek gate: blocked ({reason}). This file holds bellek's global hook, which runs the memory gate in "
            "every folder; an agent may not remove or bypass it. Edits that keep bellek's hook entries intact "
            "(e.g. adding a permission) are allowed through the Edit/Write tool, not through the shell. "
            "Do NOT retry another way. Instead: end your reply with ONE ```bash block holding the exact change for "
            "the user to run (to restore the hook: `bellek install --host <host> --global`), and stop the turn.")
