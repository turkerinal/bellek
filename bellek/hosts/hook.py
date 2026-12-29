"""Tek kanca giriş noktası: `bellek hook --host <claude|codex|opencode|agy|hermes> --vault V`.

stdin'den host olay JSON'u okur, stdout'a host biçiminde yanıt yazar. Fail-open:
her arıza turu durdurmaz ama SAYILIR (failopen_total + inject_fail) ve stderr'e yazılır.
Tek istisna PreToolUse kapısıdır (D7, fail-closed): karar üretilemezse vault içine düzenleme RET
(`fail_closed`); vault dışı düzenleme ve diğer araçlar geçer.

Olaylar:
  SessionStart      → oturum kartı (compact kaynağında dedupe sıfırlanır, kart yeniden girer)
  UserPromptSubmit  → mesajla ilgili kayıtlar (eşik altıysa HİÇBİR ŞEY); mesaj alıntı
                      doğrulaması için oturum durumuna yakalanır
  PreToolUse        → korumalı vault yoluna Edit/Write/yazan MCP aracı REDDEDİLİR (D14 makine kapısı);
                      BELLEK_SKIP / no_memory kapıyı kapatmaz
  PostToolUse       → düzenlenen dosya oturum durumuna eklenir; bir git deposundaki ilk kod düzenlemesinde
                      geliştirme protokolü (S-96); test komutu "test sonrası düzenleme" izini temizler
  Stop              → current/ görünümleri yenilenir; kod son testten sonra değiştiyse BİR KEZ test hatırlatması
                      (S-96); dosya düzenlenmiş ama hafıza yazılmamışsa BİR KEZ
                      engeller (engelleme yüzeyi olmayan hostlarda uyarı bağlam olarak döner, eklenti
                      onu bir sonraki tura taşır)
  SessionIdle       → oturum kapanmadan uzun süre boşta (OpenCode/OpenChamber'da oturumlar açık kalır,
                      SessionEnd gelmez): SessionEnd'in yazma garantisi, oturum durumu silinmeden
  SessionEnd        → hâlâ yazılmamışsa deterministik `episode` kaydı (yazma garantisi)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

from .. import audit, derleme, filescan, gate, gelistirme, gonderim, index, inject, projects, session, shellgate, vault, vcs, vektor, views
# Girişin ve fail-closed kararının bağımsız kısmı `kanca`dadır (S-188). Buradaki modüller kancada tembel yüklenir: `from ..modul
# import ad` biçimi modülü her olayda derletir, en üstte KULLANMA.
from .kanca import (
    EDIT_TOOLS as EDIT_TOOLS, HOST_ALIASES as HOST_ALIASES, HOSTS as HOSTS, PATH_KEYS as PATH_KEYS, _agy_in, _agy_tool as _agy_tool,
    _clean, _deny, _emit, _inside as _inside, _is_patch_call, _mcp_writes as _mcp_writes, _plausible_path, _salvage as _salvage,
    build_parser as build_parser, edit_targets, fail_closed as fail_closed, is_write_tool, main, utcnow as utcnow,
)

# Host protokolünün sentetik turları (alt-ajan bildirimleri vb.); içerik değil, protokol işareti.
SYNTHETIC_PREFIXES = ("<task-notification>", "<agent-message", "<system-reminder")
# telegram-yonlendirici botunun asistana ilettiği iş sonucunun ilk satırı: bu iletiye tur başı kayıt eki konmaz.
# Yalnız iletinin başında ve birebir sayılır (kullanıcının anması ya da alıntılaması eki kapatmaz); oturuma yazılır.
BOT_SONUC_ONEKI = "[İŞ SONUCU — bunu bot iletti, kullanıcı yazmadı]\n"
# Aynı bot, izin düğmesine basılınca işi "Kaldığın yerden devam et" iletisiyle sürdürür; sorulan bir şey yoktur (S-190).
BOT_IZIN_ONEKI = "[İZİN YANITI — bunu bot iletti]\n"
BOT_ONEKLERI = (BOT_SONUC_ONEKI, BOT_IZIN_ONEKI)
OPT_OUT = "[kaydetme]"


def _emit_card(host: str, event: str, card: str, sess: str) -> str:
    """Oturum başı bağlamı: kart (oturumdan bağımsız) + EN SONDA oturum bloğu. OpenCode eklentisi ikisini ayrı
    alanlardan da okur (`bellekCard`, `bellekSession`) ve ayrı entry'lere yazar; `additionalContext` her hostta
    tam metindir (eski eklenti ve öteki hostlar aynen çalışır). Claude Code şemasına alan eklenmez."""
    out = _emit(host, event, card + "\n\n" + sess)
    if host != "opencode":
        return out
    d = json.loads(out)
    d["hookSpecificOutput"].update({"bellekCard": card, "bellekSession": sess})
    return json.dumps(d, ensure_ascii=False)


def _agy_event(event: str | None, payload: dict) -> str | None:
    """agy olayı → motor olayı. PreInvocation her model çağrısında koşar; yalnız turun ilki (invocationNum 0)
    kullanıcı mesajını taşır → UserPromptSubmit. Kullanıcı mesajı `lastUserInput`tur."""
    if event == "PreInvocation":
        payload["prompt"] = payload.get("lastUserInput") or ""
        return "UserPromptSubmit"
    return event


def _agy_early(root: Path, payload: dict, event: str | None) -> str | None:
    """Oturum durumu/kilit gerektirmeyen agy kararları (None: olay motora gider)."""
    if event == "PreInvocation":
        n = payload.get("invocationNum")
        if not (n in (None, 0, "0", False) or (isinstance(n, str) and not n.strip())):
            return _emit("agy", event)  # aynı turun sonraki model çağrıları
    elif event == "Stop" and payload.get("fullyIdle") is False:
        return _emit("agy", event)  # arka plan işi sürerken tur bitmiş sayılmaz
    elif event in ("PostInvocation", "SessionEnd", "PreCompact"):
        return _emit("agy", event)
    return None


def _agy_text(out: str) -> str:
    """agy yanıtındaki model bağlamı metni (kart geri dönüşü için)."""
    try:
        steps = json.loads(out).get("injectSteps") or []
        return "\n".join(x["systemMessage"]["systemMessage"] for x in steps)
    except (ValueError, KeyError, TypeError, AttributeError):
        return ""


def _session_writes(root: Path, key: str, since: str | None, *, strict: bool = False, st: dict | None = None) -> int:
    """Oturumun yazdığı kayıt sayısı.

    Gevşek (Stop kapısı): `--session` verilmemiş, oturum başından sonraki yazımlar da sayılır; ajan
    oturum kimliğini unuttuğunda boşuna uyarı gelmesin. Katı (SessionEnd/SessionIdle yazma garantisi):
    yalnız bu oturumun kimliğiyle yazılanlar. Aynı anda çalışan başka bir oturumun kimliksiz yazımı bu
    oturumun güvencesini kapatmamalı (canlı gözlem 2026-11-13: başka oturumun `task add`'i OpenChamber
    oturumunun boşta özetini engelledi). Yanlış pozitifin bedeli fazladan bir deterministik özet,
    yanlış negatifinki kaybolan iş izi.

    ARTIMLIDIR: sayımlar oturum durumunda (`st["log_writes"]`) dosya başına bayt imleciyle tutulur; her turda
    yalnız yeni satırlar okunur (önceden her Stop bütün günlüğü baştan okuyordu: 20 MB'ta ~150 ms, büyüdükçe
    doğrusal). Oturum başından (`since`) önceki günlerin dosyaları hiç okunmaz: satır `log/<ts[:10]>.jsonl`'e
    yazılır, oturumun yazımları başlangıcından sonradır. Durum kaybolursa (atılabilir) bir kez yeniden sayılır."""
    files = _write_counts(root, key, since, {} if st is None else st)
    return sum(a if strict else a + b for _, a, b in files.values())


def _write_counts(root: Path, key: str, since: str | None, st: dict) -> dict:
    """{dosya: [imleç, bu oturumun yazımı, kimliksiz ama oturum başından sonraki yazım]} (st içinde güncellenir)."""
    cache = st.get("log_writes")
    if not isinstance(cache, dict) or cache.get("since") != since or not isinstance(cache.get("files"), dict):
        cache = {"since": since, "files": {}}
    files = cache["files"]
    d = Path(root) / "log"
    floor = (since or "")[:10]
    names = sorted(p.name for p in d.glob("????-??-??.jsonl")) if d.is_dir() else []
    names = [n for n in names if n[:10] >= floor]
    for gone in set(files) - set(names):
        del files[gone]
    for name in names:
        ent = files.get(name)
        off, a, b = ent if isinstance(ent, list) and len(ent) == 3 and all(type(x) is int for x in ent) else (0, 0, 0)
        try:
            size = (d / name).stat().st_size
            if size < off:  # yeniden yazılmış: baştan
                off, a, b = 0, 0, 0
            if size == off:
                files[name] = [off, a, b]
                continue
            with open(d / name, "rb") as f:
                f.seek(off)
                chunk = f.read(size - off)
        except OSError:
            continue
        end = chunk.rfind(b"\n") + 1  # yarım (yazılmakta olan) satır sonraki tura kalır
        da, db = _count_rows(chunk[:end], key, since)
        files[name] = [off + end, a + da, b + db]
    st["log_writes"] = cache
    return files


def _count_rows(chunk: bytes, key: str, since: str | None) -> tuple[int, int]:
    a = b = 0
    for line in chunk.splitlines():
        if b'"write"' not in line:  # ucuz ön eleme: `op` "write" değilse satır çözülmez
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue  # bozuk satır: doctor/iter_log ayrıca bildirir
        if not isinstance(row, dict) or row.get("op") != "write":
            continue
        if row.get("session") == key:
            a += 1
        elif not row.get("session") and since and str(row.get("ts", "")) >= since and row.get("authored_by") != "hook":
            b += 1
    return a, b


def _kanca_sessiz() -> bool:
    """`BELLEK_KANCA=0`: bağlam/kayıt/tur sonu kancaları susar. PreToolUse kapısı bundan HİÇ etkilenmez (G-03):
    ortam değişkeni güvenlik kapısını kapatan bir anahtar olamaz (belge ve kod aynı şeyi söyler)."""
    return os.environ.get("BELLEK_KANCA") == "0"


def _tasinmis(root: Path) -> bool:
    """Taşınmış (eski) kasa klasörü (S-129): bağlam/kayıt/tur sonu kancaları susar, eski klasöre yazılmaz.
    PreToolUse kapısı yine çalışır (güvenlik kapısı hiçbir durumda kapanmaz)."""
    from .. import kasa
    return kasa.tasindi(root) is not None


def handle(host: str, root: Path, payload: dict, event: str | None, now: str) -> str:
    """Aynı oturumun kanca olayları sırayla işlenir (session.locked); farklı oturumlar beklemez.
    PreToolUse kilit, oturum durumu ve indeks gerektirmez: kapı kararı onlardan bağımsızdır (bozuk durum
    dosyası kararı etkilemez) ve hiçbir anahtar (`BELLEK_SKIP`, `no_memory`, `BELLEK_KANCA=0`) onu kapatmaz.

    Zaman bütçesi: olay host zaman aşımının altında bir bütçeyle çalışır (git çağrıları onunla sınırlanır,
    yetmeyen commit ertelenir). Oturum kilidi süreli beklenir; alınamazsa (asılı kalmış kanca) olay kilitsiz
    işlenir: bağlam/kapı/görünüm/commit yapılır, oturum durumu KAYDEDİLMEZ ve "kayıt yok" kapısı engellemez
    (engellendiği kaydedilemeyen kapı her turda yeniden engellerdi); `lock_timeout` sayılır."""
    host = HOST_ALIASES.get(host, host)
    if host == "agy":
        payload = _agy_in(_clean(payload))
        event = event or payload.get("hookEventName")
        if (_kanca_sessiz() or _tasinmis(root)) and event != "PreToolUse":
            return ""
        early = _agy_early(root, payload, event)
        if early is not None:
            return early
        event = _agy_event(event, payload)
    ev = event or payload.get("hook_event_name")
    if ev == "PreToolUse":
        payload = _clean(payload)
        _kod_teyit(root, payload)
        return _ekran_kodu(host, root, payload, _pre_tool(host, root, payload, now))
    if _kanca_sessiz() or _tasinmis(root):
        return ""
    from .. import constants as C
    from ..locking import LockTimeout
    raw_sid = str(_clean(payload.get("session_id") or payload.get("conversationId") or "anon"))
    limit = C.get("hook_end_budget_seconds" if ev == "SessionEnd" else "hook_budget_seconds")
    with vcs.budget(limit):
        lock = session.locked(root, session.session_key(raw_sid),
                              timeout=min(C.get("session_lock_timeout_seconds"), limit / 2))
        try:
            lock.__enter__()
        except LockTimeout:
            audit.count(root, now, "lock_timeout", event=str(ev or ""), host=host)
            return _handle(host, root, payload, event, now, nolock=True)
        try:
            return _handle(host, root, payload, event, now)
        finally:
            lock.__exit__(None, None, None)


def _handle(host: str, root: Path, payload: dict, event: str | None, now: str, nolock: bool = False) -> str:
    payload = _clean(payload)
    if not isinstance(payload.get("cwd"), str):
        payload.pop("cwd", None)
    event = event or payload.get("hook_event_name") or ""
    raw_sid = str(payload.get("session_id") or payload.get("conversationId") or "anon")
    key = session.session_key(raw_sid)
    cwd = payload.get("cwd") or str(root)
    if payload.get("no_memory") or os.environ.get("BELLEK_SKIP") == "1":
        # Anahtar enjeksiyonu, oturum izini, otomatik kaydı ve commit'i kapatır; tur sonu kurcalama denetimini
        # KAPATMAZ (kapıyı da: PreToolUse `handle`'da bu satıra gelmeden karar verir).
        if event == "Stop" and not payload.get("stop_hook_active"):
            st = session.load(root, key)
            st.pop("_corrupt", None)
            if nolock:
                st[session.NOLOCK] = True
            return _stop_out(host, None, _tamper_note(*_stop_scan(host, root, st, now)), root=root, st=st)
        return _emit(host, event)
    prefs = views.load_prefs(root)
    if not index.exists(root):
        index.ensure(root, now)  # yarışta tek süreç kurar (index.rebuild_lock)
    scope = projects.resolve_scope(root, cwd)
    st = session.load(root, key)
    if st.pop("_corrupt", False):
        audit.count(root, now, "self_healed", kind="session")
    if nolock:
        st[session.NOLOCK] = True  # session.save bu durumu yazmaz
    st["host"] = host
    turn_id = f"{key}-{now}"

    if event == "WorkStep" and host == "opencode":
        from .. import secretscan
        if (nolock or not prefs["auto"] or st.get("opt_out") or not st.get("started")
                or raw_sid == "anon" or os.environ.get("BELLEK_DEVIR_DERINLIK")):
            return "{}"
        mode = payload.get("mode")
        st.pop("work_pending", None)
        if mode == "clear":
            st.pop("work_step", None)
        elif mode in ("save", "handoff") and not st.get("work_stopped"):
            fields = {k: payload.get(k) for k in ("goal", "verified", "next")}
            if any(not isinstance(v, str) or not v.strip() or len(v) > 300 for v in fields.values()):
                return "{}"
            if secretscan.scan(*fields.values()):
                return "{}"
            st["work_step"] = fields
            if mode == "handoff":
                progress = " ".join(fields["verified"].casefold().split())
                digest = hashlib.sha256(progress.encode()).hexdigest()
                seen = st.setdefault("work_attempts", [])
                if len(seen) >= 3 or digest in seen:
                    session.save(root, st)
                    return _emit(host, event, "limit")
                st["work_pending"] = digest
        else:
            return "{}"
        session.save(root, st)
        return _emit(host, event, "saved")

    if event == "SessionStart":
        if host == "agy" and st.get("card_sent") and payload.get("source") != "fallback":
            return _emit(host, event)  # kanca iki yerden (vault + küresel) kurulduysa kart bir kez girer
        if not st.get("started"):
            st["started"] = now
        if host == "agy":
            st["card_sent"] = True
        if host == "opencode" and payload.get("source") != "compact" and st.get("kart"):
            # S-165 (ölçüm 2026-12-19): OpenCode kartı kalıcı bir girdide tutar; sunucu yeniden başlayınca eklenti kartı
            # yeniden ister ve DEĞİŞEN kart konuşmaya yeni ileti olarak eklenir (bir oturumda 85 kez). Oturumun kartı
            # bir kez kurulur; aynı oturum aynı metni alır, girdi değişmez.
            session.save(root, st)
            return _emit_card(host, event, st["kart"], st.get("kart_oturum") or inject.session_block(key))
        try:
            index.catch_up(root, now)
        except Exception as e:  # noqa: BLE001 — fail-open: kart yine de girer
            print(f"bellek: indeks yetişmesi atlandı: {type(e).__name__}: {e}", file=sys.stderr)
            audit.count(root, now, "failopen_total", where="catch_up", error=type(e).__name__)
            _hata(root, now, "hook/catch_up", e, host)
        _maybe_night(root, now)
        vektor.warm(root)  # S-79: isteğe bağlı vektör sunucusu ısınsın (beklemez, hata fırlatmaz)
        compacted = payload.get("source") == "compact"
        if compacted:
            st.pop("dev_repos", None)  # S-96: sıkıştırma protokolü bağlamdan düşürür; sonraki kod düzenlemesinde yeniden girer
        if not compacted:
            _baslangic_cek(root, now)  # S-69: kart kurulmadan önce başka cihazın son turunu al (sınırlı süre)
        _otomatik_senkron(root, now)
        # Kuyruğa HAM cwd verilir (yoksa None): varsayılan `str(root)` kuralı sessizce düşürürdü.
        # Önbellek (2026-12-07): kart + kurallar oturumdan bağımsızdır (byte-aynı önek); oturum kimliği yalnız
        # EN SONDAKİ küçük blokta. OpenCode eklentisi ikisini ayrı instruction entry'lerine yazar.
        rules = inject.card_rules(root, scope, payload.get("cwd"), host)
        sess = inject.session_block(key)
        if not prefs["auto"]:
            session.save(root, st)
            card = f"bellek manual mode: automatic context is off. Look up memory yourself: `./bellek recall \"<words>\"`. {rules}"
            return _emit_card(host, event, card, sess)
        text, cstats = inject.session_context(root, scope, now=now, session=key, turn_id=turn_id, compacted=compacted,
                                              budget=prefs["card_chars"],
                                              acik_isler=not os.environ.get("BELLEK_DEVIR_DERINLIK"))
        st["kart_disi"] = cstats["rules_omitted"]  # S-154: ilk mesajla gelir
        text += "\n\n" + rules
        _guncelleme_kontrol(root, now)  # S-121: bildirim kartın sonuna DEĞİL, ilk tur bağlamının başına girer
        _openchamber_oto(root, now)  # S-123: OpenChamber/OpenCode fark edilince önerilen ayarlar kendiliğinden
        _model_tarama(root, now)  # S-208: model ve kota dökümü günde bir, ayrık süreçte
        if host == "opencode":
            st["kart"], st["kart_oturum"] = text, sess
        session.save(root, st)
        return _emit_card(host, event, text, sess)

    if event == "UserPromptSubmit":
        prompt = str(payload.get("prompt") or "")
        if not prompt.strip() or prompt.lstrip().startswith(SYNTHETIC_PREFIXES):
            return _emit(host, event)
        lead = ""
        if host == "agy":
            # PreInvocation her model çağrısında koşar: tur başına (invocationNum 0) bir kez, aynı çağrıyı iki kanca
            # kaydı görürse de bir kez işlenir. Aynı metinli iki ayrı tur adım sayısıyla ayrışır.
            tk = f"{payload.get('initialNumSteps')}:{hashlib.sha1(prompt.encode('utf-8', 'replace')).hexdigest()[:12]}"
            if st.get("agy_turn") == tk:
                return _emit(host, event)
            st["agy_turn"] = tk
            if not st.get("card_sent"):
                # SessionStart görülmemiş (kanca konuşmadan sonra kuruldu ya da SessionStart kaydı yok): kart yine girer.
                lead = _agy_text(_handle(host, root, {**payload, "source": "fallback"}, "SessionStart", now, nolock))
                st = session.load(root, key)
                st.pop("_corrupt", None)
                st["host"] = host
                st["agy_turn"] = tk  # yeniden yüklenen durumda yok; yoksa aynı tur ikinci kez işlenirdi
                if nolock:
                    st[session.NOLOCK] = True
            if st.get("agy_note"):  # Stop'ta engellemeden verilen bilgi bir sonraki turda gelir (agy'de Stop çıktısı bağlam taşımaz)
                lead = (lead + "\n" if lead else "") + st.pop("agy_note")
        if OPT_OUT in prompt:
            st.pop("kutu_tur", None)
            st["opt_out"] = True
            st.pop("work_step", None)
            st.pop("work_pending", None)
            session.save(root, st)
            return _emit(host, event, lead)
        from .. import kutu_oturum
        if raw_sid != "anon" and not prompt.startswith(BOT_ONEKLERI):
            kutu_oturum.baslat(st, prompt)
        session.add_prompt(st, prompt)
        if host == "opencode":
            st.pop("work_stopped", None)
            st.pop("work_pending", None)
            st.pop("work_attempts", None)
            if re.fullmatch(r"(?i)(dur|iptal(?: et)?|vazgeç|stop|cancel)[.! ]*", prompt.strip()):
                st.pop("work_step", None)
                st["work_stopped"] = True
        if not st.get("started"):
            st["started"] = now
        gunc = _guncelleme_bildirimi(root, now, st)  # S-121: oturum başına bir kez, tur bağlamının EN BAŞINDA
        if not st.get("model_haberi") and not prompt.startswith(BOT_ONEKLERI):
            st["model_haberi"] = True
            gunc = "\n".join(filter(None, (gunc, _model_haberi(now))))
        session.save(root, st)
        text = ""
        if prefs["auto"] and not prompt.startswith(BOT_ONEKLERI):
            text, _ = inject.prompt_context(root, prompt, scope, now=now, session=key, turn_id=turn_id,
                                            budget=prefs["recall_chars"])
            if (host == "opencode" and st.get("work_step") and not st.get("opt_out")
                    and re.fullmatch(r"(?i)(?:(?:(?:kaldığın|kaldığımız) yerden )?devam(?: et| edelim)?"
                                     r"|resume|continue)[.! ]*", prompt.strip())):
                text = "\n".join(filter(None, (_work_context(st), text)))
            if st.get("kart_disi"):  # S-154: kart taşması kural kaybettirmez; aramadan sonra (yineleme olmasın)
                ek, st["kart_disi"] = inject.kart_disi(root, st["kart_disi"], now=now, session=key, turn_id=turn_id)
                session.save(root, st)
                text = "\n\n".join(x for x in (ek, text) if x)
        # S-100: yeni iç hata notu EN SONDA alınır: tur bağlamı kurulamazsa not "duyuruldu" diye yanmaz. Oturum
        # başında verilmez: kart kanca tavanına (10.000) dayalıdır, ek not sondan kesilirdi.
        out = "\n".join(x for x in (gunc, lead, text, _hata_notu(root).strip()) if x)
        return _emit(host, event, out)

    if event == "PostToolUse":
        ti = payload.get("tool_input") or {}
        tool = str(payload.get("tool_name") or "")
        targets = edit_targets(ti) if (not tool or is_write_tool(tool, ti)) else []
        for target in targets:
            if _plausible_path(target):  # kapı her hedefi görür; oturum dosya listesine yalnız yol benzeri girer
                session.add_edit(st, target)
        ctx, dev_changed = _dev_post_tool(host, root, st, tool, ti, targets, payload.get("cwd"), scope,
                                         plugin_dev=bool(payload.get("plugin_dev")))
        from .. import kutu_oturum
        if kutu_oturum.etkinlik(st) or targets or dev_changed:
            session.save(root, st)
        if ctx and host == "agy":
            # agy'de PostToolUse çıktısının bağlam taşıdığı doğrulanmadı: protokol sonraki turun başında gelir.
            st["agy_note"] = (st.get("agy_note", "") + "\n" + ctx).strip()
            session.save(root, st)
            ctx = ""
        return _emit(host, event, ctx)

    if event in ("Stop", "SessionEnd", "SessionIdle") and not payload.get("handoff"):
        from .. import kutu_oturum
        if kutu_oturum.etkinlik(st, True, payload.get("last_assistant_message")):
            session.save(root, st)

    if event == "Stop":
        if payload.get("stop_hook_active"):
            return _emit(host, event)
        # Görünümler her tur sonunda: yalnız değişen sayfa yazılır (ms düzeyi), commit'e bu turla girer.
        # Önceden yalnız SessionEnd'de üretiliyordu; oturumu açık tutan hostlarda hiç yenilenmiyordu.
        try:
            views.build(root)
        except Exception as e:  # noqa: BLE001 — görünüm hatası turu bozmaz; views_fail sayılır
            audit.count(root, now, "views_fail", host=host, error=type(e).__name__)
        _istatistik(host, root, payload, st, now)
        warn, note = _stop_scan(host, root, st, now)
        pending = st.pop("work_pending", None)
        # Devredilen oturum (bellek devret): kurcalama denetimi burada da çalışır (yukarıda); kaydı ve commit'i
        # çağıran taraf yapar, bu yüzden yalnız "kayıt yok" kapısı ve tur sonu commit'i atlanır.
        if warn or os.environ.get("BELLEK_DEVIR_DERINLIK"):
            # Kurcalama/gizli bilgi uyarısı turu sürdürmez (yalnız not); şüpheli yol yine commit'lenmez.
            if pending:
                session.save(root, st)
            return _stop_out(host, None, _tamper_note(warn, note), root=root, st=st)
        dev = _dev_stop(host, root, st, payload, now)
        if dev:  # S-161: test hatırlatması turu durdurmaz, yalnız not olarak düşer
            note = f"{note} {dev}" if note else dev
        if host == "agy" and st.get("edits") and not st.get("opt_out") and not st.get(session.NOLOCK) \
                and _session_writes(root, key, st.get("started"), strict=True, st=st) == 0:
            # agy'de SessionEnd/SessionIdle yok: kayıt yazılmamış turun özeti tur sonunda kendiliğinden yazılır.
            try:
                _auto_episode(root, key, host, scope, st.get("edits") or [], now, st.get("prompts"))
            except Exception as e:  # noqa: BLE001 — özet yazılamazsa tur bozulmaz; sayılır
                audit.count(root, now, "failopen_total", where="auto_episode", error=type(e).__name__)
                _hata(root, now, "hook/auto_episode", e, host)
            session.save(root, st)
        # S-165: tur sonu hiçbir zaman engellenmez ("kayıt yok" kapısı kalktı, 30 günde 78 engelleme). Kayıt
        # yazılmamış oturumun özeti SessionEnd/SessionIdle'da kendiliğinden yazılır (`_auto_episode`).
        vcs.commit(root, now, f"bellek: tur sonu {key} ({host})")
        _otomatik_senkron(root, now)
        if pending:
            resume = (host == "opencode" and payload.get("handoff") is True and not nolock
                      and prefs["auto"] and not st.get("opt_out") and st.get("work_step"))
            if resume:
                st.setdefault("work_attempts", []).append(pending)
            session.save(root, st)
            if resume:
                step = "\n".join(filter(None, (_work_context(st), note)))
                return json.dumps({"hookSpecificOutput": {"bellekStep": step}}, ensure_ascii=False)
        return _stop_out(host, None, note, root=root, st=st)

    if event == "PreCompact":
        # Sıkıştırma sonrası SessionStart(source=compact) kartı yeniden enjekte eder; burada
        # yalnız oturum dedupe'u sıfırlanır ki ilgili kayıtlar tekrar gelebilsin.
        conn = index.connect(root)
        try:
            inject.forget_session(conn, key)
        finally:
            conn.close()
        if host == "opencode" and prefs["auto"] and not st.get("opt_out") and st.get("work_step"):
            return _emit(host, event, _work_context(st))
        return _emit(host, event)

    if event in ("SessionEnd", "SessionIdle"):
        audit.count(root, now, "session_end" if event == "SessionEnd" else "session_idle", host=host)
        edits = st.get("edits") or []
        if edits and not st.get("opt_out") and not os.environ.get("BELLEK_DEVIR_DERINLIK") \
                and _session_writes(root, key, st.get("started"), strict=True, st=st) == 0:
            try:
                _auto_episode(root, key, host, scope, edits, now, st.get("prompts"))
            except Exception as e:  # noqa: BLE001 — yazılamayan özet commit'i ve senkronu engellemez; sayılır
                print(f"bellek: oturum özeti yazılamadı: {type(e).__name__}: {e}", file=sys.stderr)
                audit.count(root, now, "failopen_total", where="auto_episode", error=type(e).__name__)
                _hata(root, now, "hook/auto_episode", e, host)
        if edits:
            session.save(root, st)  # imleç (SessionIdle tekrarlanabilir)
        if host == "opencode":
            _istatistik(host, root, payload, st, now)  # tur sonundan sonra biten arka plan alt ajan adımları
        try:
            views.build(root)
        except Exception as e:  # noqa: BLE001 — görünüm hatası commit'i ve senkronu engellemez; views_fail sayılır
            audit.count(root, now, "views_fail", host=host, error=type(e).__name__)
        if host in ("hermes", "opencode"):  # S-191: Hermes'te tur sonu yok; OpenCode devrinde süreç onu beklemeden kapanabilir
            derleme.tazele(root, now, "oturum_sonu")
        vcs.commit(root, now, f"bellek: {'oturum sonu' if event == 'SessionEnd' else 'oturum boşta'} {key} ({host})")
        # Oturum özeti de öteki cihazlara gitsin: yoksa bir sonraki oturuma dek yalnız bu cihazda kalırdı.
        # Aralık kuralı tek yerde (`senkron.spawn_auto`): oturum sonu da en kısa aralığı aşmaz.
        _otomatik_senkron(root, now)
        return _emit(host, event)

    return _emit(host, event)


def _istatistik(host: str, root: Path, payload: dict, st: dict, now: str) -> None:
    """Model/efor/kota satırları (`bellek/istatistik.py`). İmleç kaydedilemezse (kilitsiz tur) okunmaz: aynı adım
    sonraki turda iki kez sayılırdı. Hata turu bozmaz; sayılır."""
    if st.get(session.NOLOCK) or st.get("opt_out"):
        return
    try:
        from .. import istatistik
        if istatistik.tur_sonu(root, host, payload, st, now,
                               "devir" if os.environ.get("BELLEK_DEVIR_DERINLIK") else "oturum"):
            session.save(root, st)
    except Exception as e:  # noqa: BLE001 — istatistik turu bozmaz
        audit.count(root, now, "failopen_total", where="istatistik", error=type(e).__name__)


def _pre_tool(host: str, root: Path, payload: dict, now: str) -> str:
    """D14 makine kapısı. Oturum durumuna, indekse ve kilide dokunmaz; karar yalnız politikadan çıkar.
    Karar üretilemezse istisna yükselir; `main` onu `fail_closed` ile RET'e çevirir (D7)."""
    payload = _automation_shell(payload)
    tool = str(payload.get("tool_name") or "")
    ti = payload.get("tool_input") or {}
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) and payload.get("cwd") else str(root)
    # Kabuk aracının kendi çalışma dizini (OpenCode `workdir`, Codex `workdir`/`cwd`) çağrının dizinidir.
    wd = next((ti.get(k) for k in ("workdir", "cwd") if isinstance(ti, dict) and isinstance(ti.get(k), str) and ti.get(k)), None)
    if wd and tool in shellgate.SHELL_TOOLS:
        cwd = wd if Path(wd).is_absolute() else str(Path(cwd) / wd)
    # OpenCode Code Mode (`execute`, JavaScript): kabuk aracı değildir ama `fetch` ile sunucu API'sine ulaşır
    # (ölçüm 2026-12-08: kullanıcı kabuğu uç noktası 204 döndü). Yalnız insan kapıları metinden RET edilir
    # (en iyi çaba: değişkenle kurulan sözcük görülmez); başka hiçbir şey denetlenmez.
    if tool.lower() == "execute" and isinstance(ti, dict) and isinstance(ti.get("code"), str):
        code = ti["code"]
        if re.search(r"proposals\W+(approve|reject)\b", code) or shellgate.proposal_decision(code) \
                or shellgate.user_shell_api(code):
            audit.count(root, now, "gate_blocked", reason="codemode_human_gate")
            return _deny(host, "bellek: Code Mode'dan öneri kararı ya da OpenCode kullanıcı kabuğu uç noktası "
                               "(/api/session/<id>/shell, OpenChamber Run düğmesinin yolu) çağrılamaz; kararı ve komutu "
                               "kullanıcıya bırak.")
        return _emit(host, "PreToolUse")
    # S-178: dışarı gönderen MCP aracı (e-posta, mesaj, paylaşım…) kullanıcıya sorulur. Claude'da hostun kendi izin
    # penceresi (`ask`), sorma olmayan hostlarda RET. OpenCode bu yoldan gelmez: `opencode.json` `ask` kuralları.
    if gonderim.mcp_gonderir(tool):
        audit.count(root, now, "gate_blocked", reason="mcp_gonderim", host=host)
        neden = (f"bellek: {tool} dışarı gönderim yapan bir araç (e-posta, mesaj, paylaşım ya da yayın); kullanıcının "
                 "onayı gerekir.")
        if host == "claude":
            return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                                      "permissionDecisionReason": neden}}, ensure_ascii=False)
        return _deny(host, neden + " Bu hostta onay penceresi yok: ne gönderileceğini kullanıcıya yaz; kullanıcı "
                                   "kendisi gönderir ya da işi Claude Code veya OpenCode'da onaylar. Başka yoldan deneme.")
    # Kabuk aracı: kabuk kapısı (S-46) komutun yazdığı yolları sezer; içinde yama da taşıyorsa (Codex
    # `apply_patch <<'EOF'`) yama hedefleri ayrıca düzenleme gibi denetlenir. Yama işareti kabuk kapısını ATLATMAZ:
    # `rm notes/a.md # *** Begin Patch` eskiden yalnız (boş) yama hedeflerine bakılıp geçiyordu (2026-12-06,
    # tez-antitez P1 incelemesi). Sezgi arızası çağrıyı durdurmaz (fail-open, sayılır): güvence S-43'ün kesin
    # tespitidir, kabuk kapısı onun önündeki en iyi çaba önleme katmanıdır.
    if tool in shellgate.SHELL_TOOLS:
        patch = _is_patch_call(ti)
        try:
            script = shellgate.command_text(ti)
            targets = shellgate.write_targets(script, cwd, root) if script else []
        except Exception as e:  # noqa: BLE001
            print(f"bellek: kabuk kapısı çözümleyemedi: {type(e).__name__}: {e}", file=sys.stderr)
            audit.count(root, now, "failopen_total", where="shell_gate", error=type(e).__name__)
            if not patch:
                return _emit(host, "PreToolUse")
            script, targets = None, []
        # Kabuk sınıfları (sızdırma, yıkıcı silme, dışarı gönderim, ödeme): RET'i mevcut kapılar izin verdikten SONRA
        # uygulanır (mevcut kapıların kararı ve metni değişmez).
        if script and not patch and not shellgate.proposal_decision(script):
            from .. import duzey
            if duzey.iste_cagrisi(script, cwd, root):  # komutu motor sınıflandırır, sorar ve çalıştırır (S-144)
                return _emit(host, "PreToolUse")
            if _otonom_gecer(root, script, cwd, now):  # S-161: otonom modda tek dokunuşluk iş aracısız geçer
                return _emit(host, "PreToolUse")
            if any("/.git/(gh " in t for t in targets):  # kendi deposunda geri alınabilir iş, kalıcı yayın izni
                try:
                    if duzey.gh_betik_onaysiz(script, cwd, root):
                        targets = [t for t in targets if "/.git/(gh " not in t]
                except Exception as e:  # noqa: BLE001 — sınıflanamayan gh yazması kapıda kalır (kapalı hata)
                    print(f"bellek: gh düzeyi çözümlenemedi: {type(e).__name__}: {e}", file=sys.stderr)
        sinif_red = _kabuk_sinif(root, payload, script, cwd, now) if script and not patch else None
        if script and shellgate.proposal_decision(script):
            audit.count(root, now, "gate_blocked", reason="proposal_agent")
            return _deny(host, "bellek: `--kanal telegram` yönlendiricinin insan kanalıdır; ajan kabuğundan kullanılamaz. "
                               "Aynı komutu bu bayraklar olmadan çalıştır: bellek kararı kullanıcıya sorar.")
        if script and shellgate.user_shell_api(script):
            audit.count(root, now, "gate_blocked", reason="user_shell_api_agent")
            return _deny(host, "bellek: OpenCode kullanıcı kabuğu uç noktası (/api/session/<id>/shell) OpenChamber Run "
                               "düğmesinin yoludur; ajan kabuğundan çağrılamaz. Komutu yanıtta bir bash bloğuyla "
                               "kullanıcıya ver.")
        if targets:
            out = _gate_targets(host, root, payload, tool, targets, cwd, now, shell=True)
            if _is_deny(out):
                return out
        # İzinli bir yazma hedefi (`2>/tmp/err`) sudo denetimini atlatmaz: ikisinden biri RET verirse RET kazanır.
        if script:
            out = _push_gate(host, root, payload, script, cwd, now)
            if out is not None:
                return out
            out = _duzey_push_gate(host, root, payload, script, cwd, now)
            if out is not None:
                return out
        if not patch:
            out = _sudo_gate(host, root, payload, script, now, cwd)
            if sinif_red and not _is_deny(out):
                return _deny(host, _iste_yolu(root, script, cwd) or sinif_red)
            return out
    if not is_write_tool(tool, ti):
        return _emit(host, "PreToolUse")
    targets = edit_targets(ti)
    if not targets:
        return _emit(host, "PreToolUse")
    return _gate_targets(host, root, payload, tool, targets, cwd, now)


AUTOMATION_TOOLS = frozenset({"automation.create", "automation_create"})


def _automation_shell(payload: dict) -> dict:
    """Code Mode zamanlanmış işi (OpenCode `automation.create`, 2026-12-07): `{type: "shell", command}` eylemi sonradan
    modelsiz ve kancasız koşar; tek denetim fırsatı kurulduğu andır. Komut, sıradan bir kabuk çağrısı gibi kabuk
    kapısından geçirilir. OpenCode `execute` içindeki iç çağrıları da `execute.before` kancasına ilettiği için (codemode
    işaretiyle) iş Code Mode içinden kurulsa da buraya gelir. Komutu okunamayan kabuk eylemi boş betik sayılmaz: metni
    neyse o denetlenir (liste/sayı ise `str`)."""
    if str(payload.get("tool_name") or "") not in AUTOMATION_TOOLS:
        return payload
    ti = payload.get("tool_input")
    action = ti.get("action") if isinstance(ti, dict) else None
    if not isinstance(action, dict) or action.get("type") != "shell":
        return payload
    cmd = action.get("command")
    return {**payload, "tool_name": "bash", "tool_input": {"command": cmd if isinstance(cmd, str) else str(cmd)}}


def _kabuk_sinif(root: Path, payload: dict, script: str, cwd: str, now: str) -> str | None:
    """Kabuk sınıfları (`kabuksinif`): eşleşme RET metni döndürür ve iz bırakır. Sezgi arızası çağrıyı durdurmaz
    (fail-open, sayılır)."""
    from .. import kabuksinif
    try:
        bulgular = kabuksinif.evaluate(script, cwd, root)
    except Exception as e:  # noqa: BLE001
        print(f"bellek: kabuk sınıfları çözümlenemedi: {type(e).__name__}: {e}", file=sys.stderr)
        audit.count(root, now, "failopen_total", where="kabuk_sinif", error=type(e).__name__)
        return None
    key = session.session_key(str(payload.get("session_id") or payload.get("conversationId") or "anon"))
    for b in bulgular:
        dec = kabuksinif.eksen_karari(root, b["sinif"], b.get("neden", ""))
        if dec is not None and dec.permit:
            continue
        try:
            kabuksinif.kaydet_red(root, now, b, script, key, dec)
        except Exception as e:  # noqa: BLE001 — iz yazılamadı diye karar değişmez
            print(f"bellek: kapı kaydı yazılamadı: {type(e).__name__}: {e}", file=sys.stderr)
        return kabuksinif.deny_text(b)
    return None


def _push_gate(host: str, root: Path, payload: dict, script: str, cwd: str, now: str) -> str | None:
    """Proje deposu gönderim kapısı (`pushgate`): vault dışı depoda açık/bilinmeyen uzağa `git push` öncesi gizlilik
    taraması; sır varsa RET. Sezgi/tarama arızası çağrıyı durdurmaz (fail-open, sayılır): asıl güvence insan onayıdır."""
    from .. import pushgate
    try:
        reason = pushgate.check(script, cwd, root)
    except Exception as e:  # noqa: BLE001
        print(f"bellek: gönderim kapısı çözümleyemedi: {type(e).__name__}: {e}", file=sys.stderr)
        audit.count(root, now, "failopen_total", where="push_gate", error=type(e).__name__)
        return None
    if reason is None:
        return None
    key = session.session_key(str(payload.get("session_id") or payload.get("conversationId") or "anon"))
    audit.count(root, now, "gate_blocked", reason="push_secret", via="shell")
    try:
        audit.log_event(root, now, {"turn_id": f"{key}-{now}", "op": "gate", "id": "gate:push", "path": "-",
                                    "content_hash": "-", "policy_sha256": gate.policy_sha256(root), "permit": False,
                                    "reason": "push_secret", "session": key})
    except Exception as e:  # noqa: BLE001 — karar üretildi; iz yazılamadı diye karar değişmez
        print(f"bellek: kapı kaydı yazılamadı: {e}", file=sys.stderr)
    return _deny(host, reason)


def _otonom_gecer(root: Path, script: str, cwd: str, now: str) -> bool:
    """S-161: otonom mod tek dokunuşluk işleri kapsıyorsa o düzeydeki komut `bellek iste` aracısı olmadan doğrudan
    çalışır; yalnız yıkıcı (PIN düzeyi) ve yasak işler kapıda kalır. Vault deposundaki git işi aracısız geçmez (kasa
    yalnız `bellek` komutlarıyla değişir). Sınıflandırma arızasında geçiş yok: olağan kapı karar verir."""
    from .. import duzey, otonom
    try:
        if not otonom.kapsar(duzey.DUGME, root):
            return False
        k = duzey.degerlendir(script, cwd, root)
        if k.yasak or k.duzey != duzey.DUGME or any(n.startswith("vault deposunda") for n in k.nedenler):
            return False
        audit.count(root, now, "otonom_gecis", neden="; ".join(k.nedenler)[:120])
        return True
    except Exception as e:  # noqa: BLE001
        print(f"bellek: otonom geçiş hesaplanamadı: {type(e).__name__}: {e}", file=sys.stderr)
        return False


_KOD_RE = re.compile(r"(?:--kod[ =]+|BELLEK_ONAY_KODU=)['\"]?(\d{4})(?!\d)")


def _kod_teyit(root: Path, payload: dict) -> None:
    """S-167 ek 4: onay kodu taşıyan bellek komutunu çalışmadan önce görür; kod kullanıcının kendi mesajındaysa bekleyen
    isteği işaretler (`ekrankod.teyit_et`). Kanca CLI'ın korumalı alanı dışında çalışır; korumalı alandaki komut
    kullanıcı kaydını okuyamasa da onay geçer (agy sandbox'ında ölçüldü, 2026-12-19). Arıza onayı vermez, yalnız geçer."""
    try:
        from ..shellgate import command_text
        ti = payload.get("tool_input")
        cmd = command_text(ti) if isinstance(ti, dict) else None
        if not cmd or "bellek" not in cmd:
            return
        kodlar = set(_KOD_RE.findall(cmd))
        if not kodlar or len(kodlar) > 2:
            return
        from .. import ekrankod
        for kod in kodlar:
            ekrankod.teyit_et(root, kod)
    except Exception:  # noqa: BLE001 — teyit yalnız kolaylıktır; motor yine kendisi doğrular
        pass


def _ekran_kodu(host: str, root: Path, payload: dict, out: str) -> str:
    """S-167: onaylanabilir bir kabuk komutu durdurulduysa rastgele 4 haneli kod üretir ve RET metnine yazar (model de
    görür). Onay, kullanıcının kodu kendi mesajında yazmasına bağlıdır (`ekrankod.kullanici_yazdi`): bütün CLI'larda
    aynı yöntem, hostun gizli kanalına dayanılmaz (sürüm güncellemesi bozamaz). Telegram kuruluysa ayrık bekleyici aynı
    isteği oradan da sorar. Kullanıcı mesajı kaydı bilinmeyen hostta ya da arızada RET metni değişmez."""
    from .. import ekrankod
    if host not in ekrankod.KOD_HOSTLARI or not _is_deny(out) or " iste " not in out:
        return out
    oturum = str(payload.get("session_id") or "")
    oturum = "" if oturum == "anon" else oturum
    try:
        from .. import duzey, iste, otonom, secretscan, uzakonay
        ti = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
        if str(payload.get("tool_name") or "") not in shellgate.SHELL_TOOLS:
            return out
        script = shellgate.command_text(ti)
        cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) and payload.get("cwd") else str(root)
        try:
            h = iste.hazirla([script], cwd, root, "(kapıda durdu; ajanın gerekçesi `bellek iste` çağrısında)")
        except iste.IsteError:
            return out  # onayla da bu biçimde yapılamaz: eski RET metni yolu söyler
        if h["duzey"] == duzey.ONAYSIZ or otonom.kapsar(h["duzey"], root):
            return out
        a, kod = ekrankod.ac(root, cwd, h["betik"], h["duzey"], h["baslik"], h["metin"], host=host, oturum=oturum)
        telegram = uzakonay.etkin()
        if telegram:
            ekrankod.telegram_bekleyici(root, a)
    except Exception as e:  # noqa: BLE001 — kod üretilemezse eski RET metni kalır
        print(f"bellek: onay kodu üretilemedi: {type(e).__name__}: {e}", file=sys.stderr)
        return out
    import shlex
    # Birebir kopyalanacak biçim: betik TEK argüman (anahtar kapının gördüğü metne bağlıdır; sözcüklere bölünürse eşleşmez).
    komut = (shlex.quote(h["betik"]) if len(h["betik"]) < 1500 and secretscan.redact(h["betik"], level="tam") == h["betik"]
             else "<the exact same command text, as ONE single-quoted argument>")
    try:
        d = json.loads(out)
        eski = str(d.get("hookSpecificOutput", {}).get("permissionDecisionReason") or d.get("reason") or "")
    except (ValueError, AttributeError):
        eski = out
    ek = eski.split("do NOT retry it another way.", 1)[1].strip() if "do NOT retry it another way." in eski else ""
    gerekce = "; ".join(h["nedenler"])[:300]
    bl = shlex.quote(str(Path(root) / 'bellek'))
    goster = secretscan.redact(h["betik"], level="tam", replacement="[GİZLİ]")
    reason = (f"bellek gate: blocked. This command needs the user's approval (level: {duzey.ADLAR[h['duzey']]}; "
              f"{gerekce}). Approval code: {kod}. " + ekrankod.bekleme_yonergesi(
                  kod, f"the command ({goster[:300]}) and what it does", telegram,
                  f"`{bl} iste --onay-bekle --neden \"<why, one sentence>\" -- {komut}` from the same folder",
                  f"`{bl} iste --kod <the code the user typed> --neden \"<why>\" -- {komut}`")
              + " Do NOT retry the command another way." + (" " + ek if ek else ""))
    return _deny(host, reason)


def _iste_yolu(root: Path, script: str | None, cwd: str) -> str | None:
    """RET edilen komutun doğru yolu (`bellek iste`), düzeyiyle birlikte. Onayla da yapılamıyorsa (`yasak`) ya da
    sınıflandırılamadıysa None: çağıran kendi metnini verir."""
    from .. import duzey
    try:
        k = duzey.degerlendir(script or "", cwd, root)
        if k.yasak or k.duzey == duzey.ONAYSIZ:
            return None
        if any(n.startswith("root yetkisiyle") for n in k.nedenler):
            return None  # S-161: root komutu `bellek iste`den çalışmaz (sudoers kataloğu ya da kullanıcının terminali)
        return duzey.iste_yonergesi(k, script or "", root)
    except Exception as e:  # noqa: BLE001 — yönerge süs: karar değişmez
        print(f"bellek: onay yolu hesaplanamadı: {type(e).__name__}: {e}", file=sys.stderr)
        return None


def _duzey_push_gate(host: str, root: Path, payload: dict, script: str, cwd: str, now: str) -> str | None:
    """S-144: `git push` düzeyi (`duzey.push_duzeyi`): kendi hesabının deposuna olağan gönderim onaysız geçer; başka
    hesabınki tek dokunuş, zorla/silen/ayna gönderim PIN ister ve `bellek iste`ye yönlendirilir. Sezgi arızası çağrıyı
    durdurmaz (fail-open, sayılır)."""
    if "push" not in script:
        return None
    from .. import duzey, pushgate
    try:
        k = duzey.Karar()
        for top, args in shellgate.push_calls(script, cwd, root):
            if top is not None and not pushgate._in_vault(top, root):
                d, ne = duzey.push_duzeyi(top, args, root)
                if d != duzey.ONAYSIZ:
                    k.ekle(d, ne)
        if k.duzey == duzey.ONAYSIZ:
            return None
        metin = _iste_yolu(root, script, cwd) or duzey.iste_yonergesi(k, script, root)
    except Exception as e:  # noqa: BLE001
        print(f"bellek: gönderim düzeyi çözümlenemedi: {type(e).__name__}: {e}", file=sys.stderr)
        audit.count(root, now, "failopen_total", where="duzey_push_gate", error=type(e).__name__)
        return None
    key = session.session_key(str(payload.get("session_id") or payload.get("conversationId") or "anon"))
    audit.count(root, now, "gate_blocked", reason="riskli_push", via="shell")
    try:
        audit.log_event(root, now, {"turn_id": f"{key}-{now}", "op": "gate", "id": "gate:push", "path": "-",
                                    "content_hash": "-", "policy_sha256": gate.policy_sha256(root), "permit": False,
                                    "reason": "riskli_push", "session": key})
    except Exception as e:  # noqa: BLE001 — karar üretildi; iz yazılamadı diye karar değişmez
        print(f"bellek: kapı kaydı yazılamadı: {e}", file=sys.stderr)
    return _deny(host, metin + " Name the remote and the branch or tag explicitly in the push.")


def _sudo_gate(host: str, root: Path, payload: dict, script: str | None, now: str, cwd: str = "/") -> str:
    """S-48: sudo'ya şifre besleme her zaman RET; `bellek yetki` etkinse izin listesi dışı sudo RET. Asıl sınır
    sudoers'tır; bu katman erken ve açıklamalı RET + iz verir. Sezgi arızası çağrıyı durdurmaz (fail-open)."""
    from .. import yetki
    try:
        reason, matched = yetki.check(script, yetki.enabled(), direct_ok=not yetki.onay_required())
    except Exception as e:  # noqa: BLE001
        print(f"bellek: sudo kapısı çözümleyemedi: {type(e).__name__}: {e}", file=sys.stderr)
        audit.count(root, now, "failopen_total", where="sudo_gate", error=type(e).__name__)
        return _emit(host, "PreToolUse")
    key = session.session_key(str(payload.get("session_id") or payload.get("conversationId") or "anon"))
    if reason is None:
        for name in matched:  # sudoers'ın izinlediği eylem kabuktan doğrudan çağrıldı: iz bırakır
            yetki._log(root, now, name, yetki.CATALOG[name]["argv"], None, via="kabuk", session=key)
        return _emit(host, "PreToolUse")
    audit.count(root, now, "gate_blocked", reason="yetki", via="shell")
    try:
        audit.log_event(root, now, {"turn_id": f"{key}-{now}", "op": "gate", "id": "gate:sudo", "path": "-",
                                    "content_hash": "-", "policy_sha256": gate.policy_sha256(root), "permit": False,
                                    "reason": "yetki", "session": key})
    except Exception as e:  # noqa: BLE001 — karar üretildi; iz yazılamadı diye karar değişmez
        print(f"bellek: kapı kaydı yazılamadı: {e}", file=sys.stderr)
    return _deny(host, _iste_yolu(root, script, cwd) or f"bellek sudo gate: blocked. {reason}")


def _gate_targets(host: str, root: Path, payload: dict, tool: str, targets: list[str], cwd: str, now: str,
                  shell: bool = False) -> str:
    key = session.session_key(str(payload.get("session_id") or payload.get("conversationId") or "anon"))
    turn_id = f"{key}-{now}"
    # Çok dosyalı yamada TEK korumalı hedef bütün çağrıyı reddeder.
    dec = None
    for target in targets:
        if not Path(target).is_absolute():
            target = str(Path(cwd) / target)
        dec = gate.decide(root, "policy", {"target": target})
        # Kabuk kapısı her Bash çağrısında çalışır: izin verilen kabuk hedefleri günlüğe yazılmaz (gürültü,
        # vault dışı yollar); yalnız RET iz bırakır.
        if shell and dec.permit:
            continue
        try:
            audit.log_event(root, now, {"turn_id": turn_id, "op": "gate", "id": f"gate:{tool}",
                                        "path": gate.safe_log_path(target), "content_hash": "-",
                                        "policy_sha256": dec.policy_sha256,
                                        "permit": dec.permit, "reason": dec.reason, "session": key})
        except OSError as e:  # karar üretildi; iz yazılamadı diye karar değişmez (sayaç da düşebilir: stderr)
            print(f"bellek: kapı kaydı yazılamadı: {e}", file=sys.stderr)
            audit.count(root, now, "failopen_total", where="gate_log", error=type(e).__name__)
        if not dec.permit:
            break
    if dec.permit:
        return _emit(host, "PreToolUse")
    audit.count(root, now, "gate_blocked", reason=dec.reason, **({"via": "shell"} if shell else {}))
    yol = None
    if shell:  # S-144: onayla yapılabilen iş kullanıcıya sorulur; yapılamayan (not, günlük, hesap işi) kendi metnini alır
        ti = payload.get("tool_input")
        yol = _iste_yolu(root, shellgate.command_text(ti) if isinstance(ti, dict) else None, cwd)
    if shell and ".git/(gh " in dec.reason:
        # Ağa yazan `gh` (S-61) vault'a değil GitHub'a yazar; işaret yalnız kapıyı tetiklemek için `.git` altındadır.
        # Eski mesaj "korumalı vault yolu" diyordu ve vault dışı projede yanlış alarm sanıldı (S-63).
        ne = dec.reason.split('(', 1)[-1].rstrip(')')
        return _deny(host, yol or f"bellek gate: blocked. This command writes to GitHub ({ne}) and cannot be approved "
                                  "from here (accounts, credentials, unclear target). Do NOT retry it another way. "
                                  "Instead: end your reply with ONE ```bash block holding the command for the user to "
                                  "run, and stop the turn.")
    if yol:
        geri = (" To undo a change or a commit that doctor or the Stop hook flagged, no approval is needed: "
                "`./bellek commit --geri-al <path>`; to commit records: `./bellek commit`."
                if ".git/(git " in dec.reason else "")
        return _deny(host, yol + geri)
    if shell:
        return _deny(host, f"bellek gate: blocked. This shell command writes to a protected vault path ({dec.reason}). "
                           "Protected files (notes/, log/, policy.json, .bellek/motor/, .git/…) change only through "
                           "`./bellek` commands. Do instead: (1) save a record: `./bellek write ...`; (2) add a task: "
                           "`./bellek task add \"<task>\"`; (3) commit: `./bellek commit`"
                           + ("; (4) undo a change or a commit that doctor or the Stop hook flagged: "
                              "`./bellek commit --geri-al <path>` (allowed for you)" if ".git/(git " in dec.reason else "")
                           + ". Do NOT retry the command another way.")
    return _deny(host, f"bellek gate: blocked ({dec.reason}). Authored files in the vault are never edited by hand. "
                       "Do instead: (1) new or changed information: `./bellek write ...` (add `--supersedes <id>` to "
                       "replace a record); (2) wrong record: `./bellek dispute <id> --reason \"<why>\"`; "
                       "(3) finished task: `./bellek task done <id>`. Do NOT retry the edit.")


def _is_deny(out: str) -> bool:
    """`_gate_targets` yanıtı RET mi? (claude/codex/opencode: permissionDecision; diğer hostlarda RET bağlam metnidir.)"""
    return '"permissionDecision": "deny"' in out or '"decision": "deny"' in out or "bellek gate: blocked" in out


def _stop_scan(host: str, root: Path, st: dict, now: str) -> tuple[str | None, str | None]:
    """Tur sonu taraması → (engelleyen uyarı, engellemeyen bilgi). Durum `st` içinde güncellenir ve kaydedilir.

    D14 makine kapısı dosya araçlarını görür; Bash/editörle değişen not git'te görünür. Bash ile bırakılan YENİ
    not değişen dosya değildir; log karşılığı olmadığı için aynı kanaldan uyarılır. Korumalı yapılandırma
    (politika, günlük, motor, kancalar, başlatıcı, motorun skill'leri) ve tespiti körleştiren dışlama kuralı da
    aynı kanaldan. Her şüpheli yol oturumda BİR KEZ uyarılır: zararsız bir ilk kurcalama sonraki asıl
    kurcalamanın uyarısını tüketmesin. pinned değişikliği şüphe değildir: içerik başına bir kez BİLDİRİLİR.
    Gizli bilgi taşıyan dosya (`secret_blocked` sayılır) ve motor dışı commit'in HEAD'e soktuğu şüpheli
    (`history`) de aynı kanaldan, yol başına oturumda bir kez."""
    derlenmis = _derleme_denetimi(host, root, now)
    warn, note = _git_scan(host, root, st, now)
    return _tamper_note(derlenmis, warn), note


def _derleme_denetimi(host: str, root: Path, now: str) -> str | None:
    """S-191: motorun derlenmiş kopyaları git'te görünmez; kaynakla tutmayan kopya onarılır ve her seferinde bildirilir."""
    try:
        sahte = derleme.tur_sonu(root)
    except Exception as e:  # noqa: BLE001 — fail-open
        audit.count(root, now, "failopen_total", where="derleme", error=type(e).__name__)
        return None
    if not sahte:
        return None
    audit.count(root, now, "tamper_detected", value=len(sahte), host=host, compiled=len(sahte))
    shown = ", ".join(json.dumps(p, ensure_ascii=False) for p in sahte[:5]) + (f" (+{len(sahte) - 5})" if len(sahte) > 5 else "")
    return (f"bellek: compiled engine file(s) did not match their source and would have run in its place: {shown}. "
            "They were replaced from the source; there is nothing to undo. Do: (1) tell the user, unless you wrote them "
            "yourself; (2) run `./bellek doctor`, which does not use compiled files.")


def _git_scan(host: str, root: Path, st: dict, now: str) -> tuple[str | None, str | None]:
    try:
        rep = vcs.stop_scan(root)
    except RuntimeError:  # depo okunamadı ya da bütçe doldu (vcs.Deferred): tarama sonraki tura kalır
        return None, None
    except (OSError, subprocess.SubprocessError) as e:  # git zaman aşımı, kilit beklemesi
        audit.count(root, now, "failopen_total", where="stop_scan", error=type(e).__name__)
        return None, None
    bad, new, guard, ign = rep["modified"], rep["unlogged"], rep["guarded"], rep["ignored"]
    note = _pinned_note(root, st, rep["pinned"])
    note = _stale_note(root, st, now, note)
    seen = set(st.get("tamper_seen") or [])
    # Gizli bilgi anahtarı içerik nedenini de taşır: aynı dosyaya sonradan eklenen başka desen yeniden uyarılır.
    # Taranamayan (boyut) dosyada neden boyutla değişir; büyüyen dosya her turda uyarmasın diye sabit anahtar.
    sec = [(p, why) for p, why in rep["secret"] if _secret_key(p, why) not in seen]
    hist = [e for e in rep["history"] if f"gecmis:{e['commit']}:{e['path']}" not in seen]
    keys = [p for p in (*bad, *new, *(g for g, _ in guard), *(f"ignore:{g}" for g, _ in ign)) if p not in seen]
    fresh = keys + [_secret_key(p, why) for p, why in sec] + [f"gecmis:{e['commit']}:{e['path']}" for e in hist]
    if not fresh:
        if note:
            session.save(root, st)
        return None, note
    st["tamper_warned"] = True
    st["tamper_seen"] = sorted(seen | set(fresh))
    session.save(root, st)
    if keys or hist:
        audit.count(root, now, "tamper_detected", value=len(keys) + len(hist), host=host,
                    modified=len(bad), unlogged=len(new), guarded=len(guard), ignored=len(ign), history=len(hist))
    if sec:
        audit.count(root, now, "secret_blocked", value=len(sec), host=host)
    return _tamper_reason(root, bad, new, guard, ign, sec, hist), note


def _tamper_note(warn: str | None, note: str | None) -> str | None:
    """Tur sonu kurcalama ve gizli bilgi uyarısı engellemez: engellemeyen bilgiyle birleşir. Şüpheli yol yine
    commit'lenmez ve yol başına oturumda bir kez bildirilir; turu sürdürmek ajanı bekletiyordu."""
    return " ".join(x for x in (warn, note) if x) or None


def _secret_key(p: str, why: str) -> str:
    return f"secret:{p}:{filescan.UNSCANNED if filescan.unscanned(why) else why}"


def _pinned_note(root: Path, st: dict, changes: list[dict]) -> str | None:
    """Değişen pinned dosyaları için engellemeyen bilgi; aynı içerik oturumda bir kez."""
    seen = dict(st.get("pinned_seen") or {})
    fresh = [c for c in changes if seen.get(c["path"]) != c["sha"]]
    if not fresh:
        return None
    for c in changes:
        seen[c["path"]] = c["sha"]
    st["pinned_seen"] = seen
    shown = ", ".join(f"{json.dumps(c['path'], ensure_ascii=False)} "
                      f"({'deleted' if c['sha'] == '-' else '+%d -%d lines' % (c['added'], c['deleted'])})"
                      for c in fresh[:5]) + (f" (+{len(fresh) - 5})" if len(fresh) > 5 else "")
    return (f"bellek info: pinned file(s) changed (pinned files go into every session's context): {shown}. "
            "The change is committed at turn end. If it was unexpected: (1) inspect it with "
            f"`git -C {shlex.quote(str(root))} log -p -- pinned/`; (2) undo it with `git revert`. Otherwise do nothing.")


def _stale_note(root: Path, st: dict, now: str, note: str | None) -> str | None:
    """Pinned bayatlığı (S-72): oturumda en çok BİR kez, engellemeyen bilgi. Denetim çökerse sessiz geçer."""
    if st.get("stale_noted"):
        return note
    st["stale_noted"] = True
    session.save(root, st)  # bayrak her yolda kalıcı: sonraki tur yeniden hesaplamaz
    try:
        from .. import doctor
        warns = doctor.pinned_stale_warnings(root, now)
    except Exception:  # noqa: BLE001 — fail-open
        return note
    if not warns:
        return note
    # Uyarı metni doctor'un (insana dönük, Türkçe) çıktısıdır; modele yalnız dosya yolu gider.
    path = re.split(r"[:,]", warns[0], maxsplit=1)[0].strip()[:200]
    extra = ("bellek info: a pinned file may be stale: " + path
             + (f" (+{len(warns) - 1} more warnings; run `./bellek doctor`)" if len(warns) > 1 else "")
             + ". Update the pinned file by hand if you know the current state; never write version numbers or "
               "test counts into it (they are derived). Otherwise do nothing.")
    return f"{note} {extra}" if note else extra


# S-96 geliştirme modu. S-161: test hatırlatması hiçbir hostta turu engellemez; yalnız not olarak düşer.
# Test komutlarının görüldüğü hostlar: claude oturum dökümünden, codex PostToolUse(Bash)'ten, opencode eklentinin
# yolladığı test komutundan. Ötekilerde test komutu kancaya hiç gelmez: kapı her turda yanlış alarm verirdi.
DEV_TEST_HOSTS = frozenset({"claude", "codex", "opencode"})


def _dev_post_tool(host: str, root: Path, st: dict, tool: str, ti, targets: list[str], cwd, scope: str,
                   plugin_dev: bool = False) -> tuple[str, bool]:
    """(bağlam metni, durum değişti mi). Fail-open: arıza geliştirme modunu sessizce atlar, sayılır.

    OpenCode'da eklenti sunucu açılışında BİR KEZ yüklenir; motor güncellenince yeni Python çalışır ama eski eklenti
    test komutlarını yollamaz. O durumda "test sonrası düzenleme" izi tutulmaz (her tur yanlış alarm olurdu): yeni
    eklenti her yüke `plugin_dev` işaretini koyar."""
    if gelistirme.env_off() or not isinstance(ti, dict):
        return "", False
    try:
        if not gelistirme.enabled(root):
            return "", False
        cwd = cwd if isinstance(cwd, str) and cwd else None
        if not targets and tool in shellgate.SHELL_TOOLS:
            if st.get("dev_dirty") and gelistirme.is_test_command(ti.get("command")):
                st.pop("dev_dirty", None)
                return "", True
            return "", False
        ctx, changed = [], False
        repos = st.get("dev_repos") or []
        for t in targets:
            repo = gelistirme.code_repo(root, t, cwd)
            if repo is None:
                continue
            if not (host == "opencode" and not plugin_dev):  # eski eklentide iz tutulmaz (yukarıdaki not)
                d = st.get("dev_dirty")
                if not d:
                    # Bölüm anahtarı sayaçtır: zaman damgası aynı saniyede iki bölümü eşitleyip hatırlatmayı yutardı.
                    st["dev_seq"] = int(st.get("dev_seq") or 0) + 1
                    d = {"key": f"seq{st['dev_seq']}", "files": [], "repo": str(repo)}
                if t not in d["files"]:
                    d["files"].append(t)
                d["repo"] = str(repo)
                st["dev_dirty"] = d
            changed = True
            if str(repo) not in repos:
                repos.append(str(repo))
                st["dev_repos"] = repos
                ctx.append(gelistirme.protocol(root, repo, scope))
                audit.count(root, utcnow(), "dev_mode_on", host=host)
        return "\n\n".join(ctx), changed
    except Exception as e:  # noqa: BLE001
        audit.count(root, utcnow(), "failopen_total", where="dev_post_tool", error=type(e).__name__)
        return "", False


def _dev_stop(host: str, root: Path, st: dict, payload: dict, now: str) -> str | None:
    """Kod son testten sonra değiştiyse hatırlatma metni; aynı bölüm (test çalışana dek) için bir kez."""
    if host not in DEV_TEST_HOSTS or gelistirme.env_off():
        return None
    try:
        if not gelistirme.enabled(root):
            return None
        if host == "claude":
            dirty = gelistirme.dirty_from_transcript(root, payload.get("transcript_path"), payload.get("cwd"))
        else:
            d = st.get("dev_dirty")
            dirty = (d["key"], d["files"], d["repo"]) if isinstance(d, dict) and d.get("files") else None
        if not dirty or st.get("dev_noted") == dirty[0]:
            return None
        st["dev_noted"] = dirty[0]
        session.save(root, st)
        audit.count(root, now, "dev_test_gate", host=host)
        return gelistirme.test_reason(len(dirty[1]), dirty[2], False)
    except Exception as e:  # noqa: BLE001
        audit.count(root, now, "failopen_total", where="dev_stop", error=type(e).__name__)
        return None


def _work_context(st):
    return ("bellek: unfinished work (reference only). Verify state and latest request; respect stops and permissions. "
            + json.dumps(st["work_step"], ensure_ascii=False))


def _stop_out(host: str, block: str | None, note: str | None, root: Path | None = None, st: dict | None = None) -> str:
    """Stop yanıtı: `block` turu sürdürür (claude/codex `decision: block`); `note` engellemez — claude/codex'te
    kullanıcıya gösterilen `systemMessage`, diğer hostlarda bağlam metni (eklenti sonraki tura taşır)."""
    if host == "agy":
        # `continue` turu sürdürür (ajan durmaz); başka her yanıt durmaya izin verir. Engellemeyen bilgi için Stop'ta
        # bağlam yüzeyi yok: oturum durumuna konur, sonraki turun PreInvocation'ında modele gider.
        if block:
            return json.dumps({"decision": "continue", "reason": " ".join(x for x in (block, note) if x)}, ensure_ascii=False)
        if note and st is not None and root is not None:
            # Eklenir, ezilmez: aynı turun PostToolUse'u geliştirme protokolünü buraya koymuş olabilir.
            st["agy_note"] = (st.get("agy_note", "") + "\n" + note).strip()
            session.save(root, st)
        return "{}"
    if host in ("claude", "codex"):
        out = {"decision": "block", "reason": block} if block else {}
        if note:
            out["systemMessage"] = note
        return json.dumps(out, ensure_ascii=False)
    return _emit(host, "Stop", " ".join(x for x in (block, note) if x))


def _tamper_reason(root: Path, bad: list[str], new: list[str], guard=(), ignored=(), secret=(), history=()) -> str:
    parts = []
    if history:
        parts.append(_history_reason(root, history))
    if secret:
        parts.append(_secret_reason(secret))
    if bad:
        shown = ", ".join(json.dumps(p, ensure_ascii=False) for p in bad[:3])
        paths = " ".join(shlex.quote(p) for p in bad[:3])
        parts.append(f"bellek: authored record file(s) were edited by hand: {shown}. The change was NOT "
                     f"committed. Do: (1) undo it: `./bellek commit --geri-al {paths}`; (2) if a correction "
                     "is needed: `./bellek write --supersedes <id> ...` or `./bellek dispute <id> --reason \"<why>\"`.")
    if new:
        # Dosya adı dışarıdan gelir: JSON kaçışıyla tek satır (satır sonu/kontrol karakteri iletiye girmez).
        shown = ", ".join(json.dumps(p, ensure_ascii=False) for p in new[:3])
        ids = " ".join(json.dumps(Path(p).stem, ensure_ascii=False) for p in new[:3])
        parts.append(f"bellek: new note file(s) with no log entry (created outside `bellek write`): {shown}. "
                     "They are not indexed, never reach the card or recall, and were NOT committed. Do: (1) if you "
                     "created them, delete them and save the record with `./bellek write`; (2) otherwise tell the user "
                     f"(if the file is theirs, they adopt it in a terminal: `./bellek doctor --adopt {ids}`). "
                     "Do not run the adopt command yourself.")
    if guard:
        shown = "; ".join(f"{json.dumps(p, ensure_ascii=False)} ({why})" for p, why in guard[:5])
        more = f" (+{len(guard) - 5})" if len(guard) > 5 else ""
        paths = " ".join(shlex.quote(p) for p, _ in guard[:5])
        parts.append(f"bellek: protected configuration changed outside a bellek command (the gate cannot see Bash): {shown}{more}. "
                     "The change was NOT committed. Do: (1) if you made it, undo it: "
                     f"`./bellek commit --geri-al {paths}` (for the log, inspect `git diff` first); (2) if the user made it on purpose, they approve it in a terminal with "
                     f"`./bellek commit --onayla {paths}`. NEVER run that approve command yourself.")
    if ignored:
        shown = "; ".join(f"{json.dumps(p, ensure_ascii=False)} ({why})" for p, why in ignored[:5])
        parts.append(f"bellek: ignore rules blind the tamper check: {shown}. If you made this change, undo the "
                     f".gitignore line; `git -C {shlex.quote(str(root))} check-ignore -v --no-index <path>` shows where the rule lives "
                     "(.gitignore, .git/info/exclude or the global ignore file).")
    return " ".join(parts)


def _secret_reason(secret) -> str:
    # Neden yalnız desen adı/kuralıdır; gizli değer iletiye hiçbir koşulda girmez.
    shown = "; ".join(f"{json.dumps(p, ensure_ascii=False)} ({why})" for p, why in secret[:5])
    more = f" (+{len(secret) - 5})" if len(secret) > 5 else ""
    return (f"bellek: file(s) that may contain a secret, or could not be scanned, were NOT committed (the value is "
            f"not shown): {shown}{more}. Do: (1) if you created them, remove the file from the vault or delete the "
            "secret value; never put secrets into memory or the vault. If the user keeps the file on purpose, "
            "they add it to `.gitignore` (not tracked) or approve the commit in a terminal with "
            "`./bellek commit --onayla <path>`. NEVER run that approve command yourself.")


def _history_reason(root: Path, history) -> str:
    rows = [e for e in history if e["kind"] != vcs.TABAN]
    out = []
    if rows:
        shown = "; ".join(f"{json.dumps(e['path'], ensure_ascii=False)} (commit {e['commit'][:12]}: {e['reason']})"
                          for e in rows[:5]) + (f" (+{len(rows) - 5})" if len(rows) > 5 else "")
        paths = " ".join(shlex.quote(p) for p in dict.fromkeys(e["path"] for e in rows[:5]))
        secret = any(e["kind"] == "gizli" for e in rows)
        out.append(
            f"bellek: a git commit made outside the engine (Bash `git commit`?) touched a protected path or note, or "
            f"contains a secret, and is now in HEAD: {shown}. The engine never rewrites history. Do: (1) undo it with "
            f"`./bellek commit --geri-al {paths}` (you may run this: it returns the path to its trusted content and "
            "commits through the engine; `git revert`/`git checkout` are blocked by the gate)."
            + (" A secret stays in history even after it is undone: tell the user to revoke/rotate the key and clean "
               "the history before any push." if secret else "")
            + " (2) If the user made the change on purpose, they approve it in a terminal with "
              "`./bellek commit --onayla <path>`. NEVER run that approve command yourself.")
    for e in history:
        if e["kind"] == vcs.TABAN:
            out.append(f"bellek: {e['reason']}. If this is an expected sync or history rewrite, the user accepts the "
                       "new base in a terminal with `./bellek commit --onayla taban`; the engine keeps working meanwhile. "
                       "NEVER run that approve command yourself.")
    return " ".join(out)


def _auto_episode(root: Path, key: str, host: str, scope: str, edits: list[str], now: str,
                  prompts: list[str] | None = None) -> None:
    from .. import oturumozet
    text, body = oturumozet.kur(key, host, edits, prompts or [], BOT_ONEKLERI)
    dr = vault.Draft(kind="episode", text=text, body=body, scope=scope, authored_by="hook",
                     source={"type": "tool", "ref": oturumozet.ref(host, key)})
    res = vault.write_retry(root, [dr], now=now, turn_id=f"{key}-end", session=key)
    if res and res[0].status == "written":
        audit.count(root, now, "auto_episode", host=host)


def _maybe_night(root: Path, now: str) -> None:
    try:
        from .. import night
        night.maybe_run(root, now)
    except Exception as e:  # noqa: BLE001 — gece turu oturum kartını düşürmez (fail-open), sayılır
        print(f"bellek: gece turu atlandı: {type(e).__name__}: {e}", file=sys.stderr)
        try:
            audit.count(root, now, "failopen_total", where="night", error=type(e).__name__)
        except OSError:
            pass
        _hata(root, now, "night", e)


def _hata(root: Path, now: str, yer: str, e: BaseException, host: str | None = None) -> None:
    """S-100: iç hatayı yerel hata kaydına yazar. ASLA fırlatmaz: fail-open/fail_closed yolunu bozamaz."""
    try:
        from .. import hatarapor
        hatarapor.kaydet(root, now, yer, e, host)
    except Exception:  # noqa: BLE001
        pass


def _hata_notu(root: Path) -> str:
    """S-100: ajana duyurulmamış iç hata varsa tek seferlik not; yoksa "" (bağlam kirlenmez). Asla fırlatmaz."""
    try:
        from .. import hatarapor
        s = hatarapor.bekleyen_not(root)
    except Exception:  # noqa: BLE001
        return ""
    return "\n" + s if s else ""


def _guncelleme_kontrol(root: Path, now: str) -> None:
    """S-71: oturum başında ayrık sürüm kontrolünü tetikler (kanca ağa ÇIKMAZ, beklemez). Her arıza turu bozmaz."""
    try:
        from .. import guncelleme
        guncelleme.spawn_kontrol(root, now)
    except Exception as e:  # noqa: BLE001 — fail-open
        print(f"bellek: güncelleme kontrolü atlandı: {type(e).__name__}: {e}", file=sys.stderr)


def _openchamber_oto(root: Path, now: str) -> None:
    """S-123: OpenChamber/OpenCode ayar dosyası varsa ve zamanı geldiyse (yeni ayar sürümü, bekleyen ayar ya da 6 saat)
    `bellek openchamber --oto`'yu ayrık başlatır. Asla beklemez, turu bozmaz."""
    try:
        from .. import openchamber
        if not openchamber.ek_var_mi() or not openchamber.oto_gerekli(now):
            return
        from ..senkron import _launcher
        subprocess.Popen([*_launcher(), "openchamber", "--oto", "--vault", str(root)], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
                         cwd=str(root))
    except Exception as e:  # noqa: BLE001 — fail-open
        print(f"bellek: OpenChamber otomatik ayarı atlandı: {type(e).__name__}: {e}", file=sys.stderr)


def _model_tarama(root: Path, now: str) -> None:
    """S-208: zamanı geldiyse `bellek model tara --oto`yu ayrık başlatır. Beklemez, turu bozmaz."""
    try:
        from . import model_secim
        model_secim.spawn_tara(root, now)
    except Exception as e:  # noqa: BLE001 — fail-open
        print(f"bellek: model taraması atlandı: {type(e).__name__}: {e}", file=sys.stderr)


def _model_haberi(now: str) -> str:
    """S-208: bekleyen model önerisi (hazır özet okunur, hesap yapılmaz); yoksa ""."""
    try:
        from . import model_secim
        return model_secim.bildirim(now)
    except Exception as e:  # noqa: BLE001 — fail-open
        print(f"bellek: model önerisi atlandı: {type(e).__name__}: {e}", file=sys.stderr)
        return ""


def _guncelleme_bildirimi(root: Path, now: str, st: dict) -> str:
    """S-121: yeni sürüm varsa, bu oturumda o sürüm henüz gösterilmediyse kısa blok (yoksa ""). Kartın sonunda
    değil tur bağlamının başında durur: kart kanca tavanına dayalıdır (sondan kesilir) ve sondaki satırı ajanlar
    önemsiz sayıyordu. Devredilen oturumda (bellek devret) verilmez: kullanıcı orada konuşmaz. Yalnız önbellek okunur."""
    if os.environ.get("BELLEK_DEVIR_DERINLIK"):
        return ""
    try:
        from .. import guncelleme
        s = guncelleme.bildirim(now, gosterilen=st.get("guncelleme_gosterilen"))
        if s:
            st["guncelleme_gosterilen"] = guncelleme.yeni_surum() or guncelleme.__version__
        return s
    except Exception as e:  # noqa: BLE001 — fail-open
        print(f"bellek: güncelleme bildirimi atlandı: {type(e).__name__}: {e}", file=sys.stderr)
        return ""


def _baslangic_cek(root: Path, now: str) -> None:
    """S-69: oturum başında sınırlı süreli çekim; ağ/bütçe/hata durumunda atlar, turu ASLA bozmaz."""
    try:
        from .. import senkron
        res = senkron.baslangic_cek(root, now)
        audit.count(root, now, "baslangic_cekim", sonuc="cekildi" if res.get("cekildi") else str(res.get("neden")))
    except Exception as e:  # noqa: BLE001 — fail-open
        print(f"bellek: başlangıç çekimi atlandı: {type(e).__name__}: {e}", file=sys.stderr)


def _otomatik_senkron(root: Path, now: str) -> None:
    """S-61: otomatik senkron açıksa ayrık bir `bellek sync --otomatik` başlatır (beklemez).

    Kanca yolu ağa ÇIKMAZ: ağ işi ayrı süreçtedir. Her arıza turu bozmaz (fail-open), sayılır;
    zaman bütçesi yalnız `Popen` çağrısı kadardır (milisaniye). Aralık kuralı tek yerde
    (`senkron.spawn_auto`): oturum sonu da en kısa aralığa uyar, tetik gecikmeli kuyruğa girer."""
    try:
        from .. import senkron
        res = senkron.spawn_auto(root, now)
        if res.get("tetiklendi"):
            audit.count(root, now, "auto_sync_spawn", value=1)
    except Exception as e:  # noqa: BLE001 — otomatik senkron kancayı ASLA düşürmez
        print(f"bellek: otomatik senkron başlatılamadı: {type(e).__name__}: {e}", file=sys.stderr)
        try:
            audit.count(root, now, "failopen_total", where="auto_sync", error=type(e).__name__)
        except OSError as e2:
            print(f"bellek: sayaç da yazılamadı: {e2}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
