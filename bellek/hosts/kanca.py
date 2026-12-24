"""Kancanın kısa giriş yolu (S-188): yalnız standart kütüphaneye dayanır, motorun kalanı olaya göre yüklenir.

- `main` kanca süresince `bellek.*` modüllerini tembel bağlar: `import` edilen modül ilk kullanıldığında yüklenir. Kurulu
  motorda derlenmiş kopyalar vardır (`derleme.py`, S-191); araç öncesi kapı kart, arama ve komut kodunu yine beklemez.
- Araç tanıma, agy çevirisi ve fail-closed kararı (D7) buradadır: motorun başka bir modülü yüklenemese de vault içine
  düzenleme RET alır, kabuk ve vault dışı işler geçer (onarım yolu açık kalır).

Bu dosya motor modülünü yalnız fonksiyon içinde yükler; en üste `from .. import` EKLEME.
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from importlib.machinery import PathFinder
from pathlib import Path
from types import ModuleType

HOSTS = ("claude", "codex", "opencode", "agy", "hermes")
# `antigravity` (0.36'ya dek tahmine dayalı adaptör) agy'nin eski adıdır: aynı adaptöre çözülür.
HOST_ALIASES = {"antigravity": "agy"}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch", "edit", "write", "patch", "multiedit",
              # agy (1.5.14, canlı): CLI `write_file`/`edit_file`; uygulama/akış kipi `write_to_file`,
              # `replace_file_content`, `multi_replace_file_content`, `sed_file`, `notebook_edit`
              "write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content",
              "sed_file", "notebook_edit"}
_PATCH_KEYS = ("command", "input", "patch")
_PATCH_HEADERS = ("*** Add File: ", "*** Update File: ", "*** Delete File: ", "*** Move to: ")
# Yol taşıyan alanlar (yerleşik araçlar + yaygın MCP dosya sunucuları: filesystem, serena, desktop-commander…).
# Taşıma/kopyalamada kaynak da hedeftir: korumalı dosyayı dışarı taşımak onu silmektir.
PATH_KEYS = ("file_path", "notebook_path", "path", "filePath", "filename", "filepath", "target", "target_path",
             "target_file", "destination", "dest", "new_path", "old_path", "source", "source_path", "uri",
             "destination_path", "absolute_path")
_LIST_KEYS = ("paths", "files", "edits", "target_files", "file_paths")
# MCP aracı (`mcp__<sunucu>__<araç>`) adı yazma/düzenleme çağrıştırıyorsa ve girdisinde yol varsa kapıya girer.
# Açık liste yerine sezgi: sunucu sayısı sınırsızdır, adlar değişir. Salt okunur araç (read_file, list_directory,
# search_files) adında bu kökler yoktur; yanlış pozitifin bedeli korumalı bir yolun o araçla OKUNAMAMASIDIR
# (Read aracı ve `bellek recall` açık kalır).
# Ad parçalara bölünür (`_`, `-`, camelCase) ve parça bu köklerden biriyle BAŞLAMALIDIR: `read_output`
# içindeki "put", `computer` içindeki "put" yazma sayılmaz.
_MCP_WRITE_ROOTS = ("write", "edit", "creat", "patch", "append", "insert", "replac", "delet", "remov", "move", "mv",
                    "renam", "copy", "cp", "save", "put", "upload", "mkdir", "apply", "modif", "overwrit", "truncat",
                    "chmod", "touch", "update", "set")
_NAME_PART = re.compile(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])")


def _mcp_writes(tool: str) -> bool:
    parts = [x.lower() for x in _NAME_PART.findall(tool.rsplit("__", 1)[-1])]
    return any(x.startswith(_MCP_WRITE_ROOTS) for x in parts)


def is_write_tool(tool: str, ti) -> bool:
    """Kapının ilgilendiği araç: yerleşik düzenleme araçları, içinde yama taşıyan kabuk çağrısı (Codex),
    yazma adlı ve yol taşıyan MCP aracı."""
    if tool in EDIT_TOOLS or _is_patch_call(ti):
        return True
    # Claude/Codex: `mcp__<sunucu>__<araç>`; OpenCode: `<sunucu>_<araç>` (S-74). Yol alanı şartı yerleşik
    # salt okunur araçları (todowrite vb.) dışarıda tutar.
    if (tool.startswith("mcp__") or "_" in tool) and isinstance(ti, dict):
        return _mcp_writes(tool) and bool(edit_targets(ti))
    return False


_PCT_SEQ = re.compile(r"(?:%[0-9A-Fa-f]{2})+")


def _file_uri_to_path(v: str) -> str:
    """`file://` URI'sini yerel dosya yoluna çevirir (ağ modülü/urllib kullanmadan, D2).

    `file:///C:/Users/x/a.md` → `C:/Users/x/a.md` (Windows sürücü harfi önündeki `/` kalkar;
    kalırsa `Path("/C:/...").resolve()` Windows'ta WinError 123 verir).
    `file:///home/x/a.md` → `/home/x/a.md`.
    """
    if v[:7].lower() != "file://":
        return v
    rest = v[7:]
    if rest[:10].lower() == "localhost/":
        rest = rest[9:]
    if "%" in rest:
        rest = _PCT_SEQ.sub(lambda m: bytes.fromhex(m.group(0).replace("%", "")).decode("utf-8", "replace"), rest)
    if (len(rest) >= 3 and rest[0] == "/" and rest[1].isascii() and rest[1].isalpha()
            and rest[2] == ":" and (len(rest) == 3 or rest[3] in ("/", "\\"))):
        rest = rest[1:]
    return rest


def _path_values(ti: dict) -> list[str]:
    out = []
    for k in PATH_KEYS:
        v = ti.get(k)
        if isinstance(v, str) and v:
            out.append(_file_uri_to_path(v))
        elif v and k in ("file_path", "notebook_path", "path"):
            out.append(str(v))  # yerleşik alanlarda metin olmayan değer de hedeftir (önceki davranış)
    for k in _LIST_KEYS:
        v = ti.get(k)
        for x in v if isinstance(v, list) else []:
            if isinstance(x, str) and x and k != "edits":
                out.append(_file_uri_to_path(x))
            elif isinstance(x, dict):
                # Öğe anahtarları da PascalCase/camelCase gelebilir (agy `{"Path": ...}`): yol alanı adı normalize edilir.
                for q, val in x.items():
                    if isinstance(q, str) and _snake(q) in PATH_KEYS and isinstance(val, str) and val:
                        out.append(_file_uri_to_path(val))
    return out


def edit_targets(ti: dict) -> list[str]:
    """Düzenleme aracının dokunduğu yollar. Codex `apply_patch` yolu alan olarak değil yama
    metninin başlıklarında taşır (`{"command": "*** Begin Patch\\n*** Update File: x"}`);
    yalnız `file_path`/`path` okunursa kapı yamayı hedefsiz sanıp geçiriyordu (D14 açığı)."""
    if not isinstance(ti, dict):
        return []
    out = _path_values(ti)
    for key in _PATCH_KEYS:
        v = _patch_text(ti, key)
        if "*** Begin Patch" in v:
            out += [ln[len(h):].strip() for ln in v.splitlines() for h in _PATCH_HEADERS if ln.startswith(h)]
    return list(dict.fromkeys(t for t in out if t))


def _plausible_path(t: str) -> bool:
    """Oturumun "değişen dosyalar" listesine girecek kadar yol benzeri mi. Düzenleme parçası anahtarları genel adlı
    olabilir (agy düzenleme öğesinde `Target` = eski metin, yol değil): kod satırı yol sanılıp otomatik episode'a
    "9 dosya değişti — ayar.py,     # Etkin …" diye giriyordu. Satır sonu taşıyan ya da boşlukla başlayan/biten
    değer yol değildir. Kapı (PreToolUse) bu süzgeçten geçmez: korunan yol denetimi her adayı görmeye devam eder."""
    return bool(t) and "\n" not in t and "\r" not in t and t == t.strip() and len(t) <= 4096


def _patch_text(ti: dict, key: str) -> str:
    """Yama taşıyabilen alanın metni; argv listesi (`["bash", "-lc", "apply_patch <<EOF…"]`) birleştirilir."""
    v = ti.get(key)
    if isinstance(v, list):
        v = "\n".join(str(x) for x in v)
    return v if isinstance(v, str) else ""


def _is_patch_call(ti) -> bool:
    return isinstance(ti, dict) and any("*** Begin Patch" in _patch_text(ti, k) for k in _PATCH_KEYS)


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _emit(host: str, event: str, context: str = "", extra: dict | None = None) -> str:
    if host == "agy":
        if event == "PreToolUse":
            return json.dumps(extra or {"decision": "allow"}, ensure_ascii=False)  # karar zorunlu alan; allow = sonraki politikaya bırak
        if extra:
            return json.dumps(extra, ensure_ascii=False)
        # systemMessage oturum akışında KALICIdır (sonraki turlarda da modelin bağlamında); ephemeralMessage kullanımdan kalktı.
        return json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": context}}]} if context else {}, ensure_ascii=False)
    out: dict = dict(extra or {})
    if context:
        out["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": context}
    return json.dumps(out, ensure_ascii=False)


def _snake(k: str) -> str:
    return re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", k).lower()


def _agy_tool(name: str, args) -> tuple[str, dict]:
    """agy araç çağrısı (`toolCall.name` + PascalCase `args`) → ortak biçim (`tool_name`, `tool_input`). Anahtarlar
    snake_case'e de çevrilir (`TargetFile` → `target_file`); `CommandLine` komut, `Cwd` çalışma dizinidir."""
    a = args if isinstance(args, dict) else {}
    if name == "run_command":
        return name, {"command": a.get("CommandLine"), "workdir": a.get("Cwd")}
    if name == "send_command_input":  # çalışan uçbirime yazılan girdi de komuttur
        return name, {"command": a.get("Input") if isinstance(a.get("Input"), str) else a.get("input")}
    if name == "call_mcp_tool":
        inner = a.get("Arguments", a.get("arguments"))
        if isinstance(inner, str):
            try:
                inner = json.loads(inner)
            except ValueError:
                inner = {}
        srv = a.get("ServerName", a.get("server_name", a.get("Server", "")))
        tool = a.get("ToolName", a.get("tool_name", a.get("Tool", "")))
        inner = inner if isinstance(inner, dict) else {}
        ti = dict(inner)
        for k, v in inner.items():  # MCP sunucusunun anahtarları da PascalCase olabilir (`Path`, `TargetFile`)
            if isinstance(k, str):
                ti.setdefault(_snake(k), v)
        return f"mcp__{srv}__{tool}", ti
    ti = dict(a)
    for k, v in a.items():
        ti.setdefault(_snake(k), v)
    return name, ti


def _agy_in(p: dict) -> dict:
    """agy kanca yükü (camelCase) → motorun ortak alanları. Yük güvenilmez veridir: yalnız bilinen alanlar okunur."""
    out = dict(p)
    out.setdefault("session_id", p.get("conversationId"))
    ws = p.get("workspacePaths")
    if not isinstance(out.get("cwd"), str) or not out.get("cwd"):
        out.pop("cwd", None)
        if isinstance(ws, list) and ws and isinstance(ws[0], str):
            out["cwd"] = ws[0]
    if isinstance(p.get("toolCall"), dict):
        out["tool_name"], out["tool_input"] = _agy_tool(str(p["toolCall"].get("name") or ""), p["toolCall"].get("args"))
    if p.get("continuationActive") is True:
        out["stop_hook_active"] = True
    return out


def _clean(v):
    """Host yükü güvenilmez veridir: yalnız surrogate (JSON `\\ud800` kaçışı) UTF-8'e yazılamaz ve oturum
    dosyası/indeks yazımını düşürür; metin olmayan `cwd` yol işlemlerini düşürür."""
    if isinstance(v, str):
        return v.encode("utf-8", "replace").decode("utf-8")
    if isinstance(v, dict):
        return {str(k): _clean(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_clean(x) for x in v]
    return v


def _deny(host: str, reason: str) -> str:
    # opencode (0.7.3): eklentinin `execute.before` kancası bu yanıtı okur ve hata fırlatarak aracı durdurur.
    if host == "agy":
        return json.dumps({"decision": "deny", "reason": reason}, ensure_ascii=False)
    if host in ("claude", "codex", "opencode"):
        return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                  "permissionDecisionReason": reason}}, ensure_ascii=False)
    # Bu sürümde PreToolUse kancası yalnız claude/codex'e kurulur; diğer hostlarda RET bilgi olarak döner.
    return _emit(host, "PreToolUse", reason)


def _basit_icinde(root: Path, target: str) -> bool:
    """`gate.inside_vault`'un yalnız `gate` yüklenemediğinde kullanılan yedeği. Harf farkını yok sayar: harf duyarlı
    dosya sisteminde de fazladan RET verebilir, eksik RET veremez."""
    k, h = (os.path.realpath(x).casefold() for x in (root, target))
    return h == k or h.startswith(k.rstrip(os.sep) + os.sep)


def _inside(root: Path, target: str, cwd: str) -> bool:
    """Hedef vault içinde mi? Yol ayrımı kapınınkiyle aynıdır (`gate.inside_vault`: sembolik bağ, `..`,
    harf duyarsız dosya sistemi); göreli hedef `_pre_tool`'daki gibi `cwd`'ye göredir. Çözümlenemezse
    içinde sayılır (fail-closed)."""
    try:
        t = Path(target)
        if not t.is_absolute():
            t = Path(cwd) / t
        try:
            from .. import gate
            icinde = gate.inside_vault
        except Exception:  # noqa: BLE001 — kapı modülü yüklenemedi: vault dışı düzenleme yine de kilitlenmesin
            icinde = _basit_icinde
        return icinde(root, str(t))
    except Exception:  # noqa: BLE001 — çözümlenemeyen yol: içinde sayılır (RET), çağıran sayar
        return True


def fail_closed(host: str, root: Path, payload, err: BaseException) -> str:
    """PreToolUse kararı üretilemedi (istisna, bozuk politika/durum). Kapının ilgilendiği düzenleme aracı
    vault içine (ya da belirlenemeyen hedefe) yazıyorsa RET; vault dışı düzenleme ve diğer araçlar geçer:
    kapının arızası kullanıcının bütün oturumunu kilitlemez."""
    why = f"{type(err).__name__}: {str(err)[:160]}"
    try:
        tool = str(payload.get("tool_name") or "")
        ti = payload.get("tool_input") or {}
        relevant = is_write_tool(tool, ti)
    except Exception:  # noqa: BLE001 — araç bile tanınamadı: ilgisiz sayılır (Read/Bash kilitlenmez)
        return _emit(host, "PreToolUse")
    if not relevant:
        return _emit(host, "PreToolUse")
    try:
        targets = edit_targets(ti)
        cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) and payload.get("cwd") else str(root)
        inside = not targets or any(_inside(root, t, cwd) for t in targets)
    except Exception:  # noqa: BLE001 — hedef belirlenemedi: düzenleme aracı için RET
        inside = True
    if not inside:
        return _emit(host, "PreToolUse")
    return _deny(host, f"bellek gate: could not reach a decision ({why}); blocked to be safe (fail-closed). "
                       "Files outside the vault are not affected. Do instead: run `./bellek doctor` and tell the user "
                       "what it reports. Do NOT try to bypass the gate; only the user can remove the hook.")


_RE_EVENT = re.compile(r'"(?:hook_event_name|hookEventName)"\s*:\s*"([A-Za-z]+)"')
_RE_TOOL = re.compile(r'"(?:tool_name|name)"\s*:\s*"([^"\\]{1,200})"')


def _salvage(raw: str, root: Path) -> dict:
    """Çözülemeyen host yükünden kapının ihtiyacı olanı kurtarır: olay adı ve araç adı. Araç bilinmiyorsa ya da
    düzenleme/yazma aracıysa hedef vault köküne işaretlenir (fail_closed RET verir); salt okunur/kabuk aracı geçer."""
    ev, tool = _RE_EVENT.search(raw), _RE_TOOL.search(raw)
    out: dict = {"hook_event_name": ev.group(1) if ev else ""}
    name = tool.group(1) if tool else "Write"
    if name == "call_mcp_tool":
        # agy'nin genel MCP sarmalayıcısı: iç araç çözülemedi; yazma aracı olabilir → düzenleme sayılır (fail-closed).
        name = "Write"
    out["tool_name"] = name
    if name in EDIT_TOOLS or name.startswith("mcp__") or not tool or _mcp_writes(name):
        out["tool_input"] = {"file_path": str(root)}  # çözülemeyen hedef vault içinde sayılır
    return out


def build_parser():
    import argparse
    ap = argparse.ArgumentParser(prog="bellek hook")
    ap.add_argument("--host", choices=(*HOSTS, *HOST_ALIASES), required=True)
    ap.add_argument("--vault", required=True)
    ap.add_argument("--event")
    # S-165: genel köprü kaldırıldı. Güncellemeden kalmış eski agy köprüsü `--bridge` ile çağırır: hiçbir şey yapılmaz.
    ap.add_argument("--bridge", action="store_true", help=argparse.SUPPRESS)
    # S-167: 0.109–0.110'un Claude PostToolUse(Bash) girdisi; güncellemeden kalmışsa hiçbir şey yapmadan çıkar.
    ap.add_argument("--yalniz-kod", dest="yalniz_kod", action="store_true", help=argparse.SUPPRESS)
    return ap


# ---------------------------------------------------------------- olaya göre yükleme

_KIMLIK = frozenset({"__class__", "__spec__", "__name__", "__loader__", "__package__", "__file__"})


class _TembelModul(ModuleType):
    """İlk kullanımda derlenip çalıştırılan modül. Nesne baştan `sys.modules`'tadır; yüklenince sıradan modüle döner.
    Yüklenemezse her kullanım aynı hatayı verir: yarım kalmış modülün işlevleri hiçbir zaman çağrılamaz."""

    def __getattribute__(self, ad):
        if ad not in _KIMLIK:
            _yukle(self)
        return ModuleType.__getattribute__(self, ad)

    def __setattr__(self, ad, deger):
        if ad not in _KIMLIK:
            _yukle(self)
        ModuleType.__setattr__(self, ad, deger)


def _yukle(m: ModuleType) -> None:
    durum = object.__getattribute__(m, "__spec__").loader_state
    if durum["hata"] is not None:
        raise durum["hata"]
    m.__class__ = ModuleType  # yükleme sürerken döngüsel içe aktarma sıradan modüldeki gibi davranır
    try:
        durum["yukleyici"].exec_module(m)
    except BaseException as e:  # noqa: BLE001 — saklanıp yeniden fırlatılır; kanca sınırı sayar
        durum["hata"] = e
        m.__class__ = _TembelModul
        raise


class _TembelYukleyici:
    def __init__(self, yukleyici):
        self.yukleyici = yukleyici

    def create_module(self, spec):
        return self.yukleyici.create_module(spec)

    def exec_module(self, m):
        spec = m.__spec__
        spec.loader = m.__loader__ = self.yukleyici
        spec.loader_state = {"yukleyici": self.yukleyici, "hata": None}
        m.__class__ = _TembelModul


class _TembelBulucu:
    """Yalnız `bellek` paketinin modülleri; alt paketlerin `__init__`'i ve başka her şey olağan yoldan yüklenir."""

    @staticmethod
    def find_spec(ad, yol=None, hedef=None):
        if not ad.startswith("bellek.") or yol is None:
            return None
        spec = PathFinder.find_spec(ad, yol, hedef)
        if spec is not None and spec.loader is not None and spec.submodule_search_locations is None:
            spec.loader = _TembelYukleyici(spec.loader)
        return spec


def main(argv: list[str]) -> int:
    sys.meta_path.insert(0, _TembelBulucu)
    try:
        return _main(argv)
    finally:
        sys.meta_path.remove(_TembelBulucu)


def akislari_kur() -> None:
    try:
        from .. import _io
        _io.utf8_stdio()
    except Exception as e:  # noqa: BLE001 — akış kodlaması kurulamadı: karar yine verilir
        print(f"bellek: {type(e).__name__}: {e}", file=sys.stderr)


def _main(argv: list[str]) -> int:
    akislari_kur()
    a = build_parser().parse_args(argv)
    if a.bridge:
        return 0
    if a.yalniz_kod:
        return 0
    a.host = HOST_ALIASES.get(a.host, a.host)
    root = Path(a.vault).expanduser()
    now = utcnow()
    # Yük sınırsız okunur: eskiden 1.000.000 karakterde kesiliyordu; kesik JSON çözülemez, boş yükle kapı
    # "ilgisiz araç" sanıp büyük bir Write'ı GEÇİRİYORDU (D14 açığı, S-74).
    raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    payload: dict = {}
    parsed = True
    try:
        try:
            payload = json.loads(raw.lstrip("\ufeff")) if raw.strip() else {}
        except (ValueError, RecursionError):
            parsed = False
            raise
        if not isinstance(payload, dict):
            payload, parsed = {}, False
            raise ValueError("host yükü JSON nesnesi değil")
        from . import hook
        out = hook.handle(a.host, root, payload, a.event, now)
    except Exception as e:  # noqa: BLE001 — kanca sınırı: fail-open, SAYILIR ve stderr'e yazılır (D8)
        print(f"bellek hook hatası ({a.host}/{a.event}): {type(e).__name__}: {e}", file=sys.stderr)
        # Buradan sonrası motorun hiçbir modülüne güvenmez: sayaç ya da hata kaydı da yüklenemeyebilir.
        try:
            if (root / ".bellek-vault").is_file():
                from .. import audit
                audit.count(root, now, "failopen_total", where="hook", error=type(e).__name__)
                audit.count(root, now, "inject_fail", host=a.host, error=type(e).__name__)
        except Exception as e2:  # noqa: BLE001
            print(f"bellek: sayaç da yazılamadı: {e2}", file=sys.stderr)
        yer = f"hook/{a.event or payload.get('hook_event_name') or payload.get('hookEventName') or '?'}"
        try:
            from .. import hatarapor
            hatarapor.kaydet(root, now, yer, e, a.host)
        except Exception:  # noqa: BLE001
            pass
        out = "{}"
        if not parsed:
            payload = _salvage(raw, root)
        if a.host == "agy":
            try:  # ham agy yükü (toolCall) ortak biçime çevrilmeden fail_closed aracı tanıyamaz → sessizce izin verirdi
                payload = _agy_in(_clean(payload)) if isinstance(payload, dict) else {}
            except Exception:  # noqa: BLE001 — çevrilemedi: ham yükten kurtarılır (düzenleme/bilinmeyen araç RET alır)
                payload = _salvage(raw, root)
        if (a.event or payload.get("hook_event_name") or payload.get("hookEventName")) == "PreToolUse":
            # Kapı fail-closed (D7): diğer olaylar host'u engellemez; düzenleme kararı üretilemediyse RET.
            out = fail_closed(a.host, root, payload, e)
    if out:
        sys.stdout.write(out)
    return 0
