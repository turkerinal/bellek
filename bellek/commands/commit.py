"""Git kaydı, onay ve geri yükleme."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import context as ctx
from .. import audit, gate
from ..locking import LockBusy


def _policy_report(root: Path) -> str:
    try:
        gaps = gate.policy_gaps(gate.load_policy_file(root))
    except (OSError, ValueError) as e:
        return f"policy.json okunamadı ({type(e).__name__}); kapı her düzenlemeyi reddeder"
    parts = []
    if gaps["missing"]:
        parts.append(f"eksik varsayılan koruma: {gaps['missing']}")
    if gaps["looser"]:
        parts.append("gevşetilmiş eksen (DOKUNULMADI; kapı varsayılanı uygular, doctor HATA verir): "
                     + ", ".join(f"{a}={f} (varsayılan {d})" for a, (f, d) in gaps["looser"].items()))
    return "; ".join(parts)


def cmd_commit(args) -> int:
    from .. import vcs
    root = ctx.find_vault(args.vault)
    if not vcs.is_repo(root):
        print("bellek: vault bir git deposu değil (`bellek git init` ile başlat)", file=sys.stderr)
        return 1
    from ..locking import WriteLock
    now = ctx.utcnow()
    if args.onayla:
        return _commit_approve(args, root, now)
    if args.geri_al:
        return _commit_restore(args, root)
    try:
        with WriteLock(root / ".locks" / "write.lock"):
            res = vcs.commit(root, now, args.message or f"bellek: {now}")
    except LockBusy:
        return ctx.EXIT_LOCK
    ctx._out(args, res, (res.get("commit") or res["reason"]) + _excluded_text(res))
    return 0 if res["committed"] or res["reason"] == "clean" else 1


def _excluded_text(res: dict) -> str:
    """Commit dışı bırakılan yollar (metin çıktısı); gizli bilgide yalnız desen adı/kural, değer asla."""
    rows = [*((p, "elle değişmiş not") for p in res.get("tampered") or ()),
            *((p, "log karşılığı yok") for p in res.get("unlogged") or ()),
            *(res.get("guarded") or ()), *(res.get("secret") or ())]
    if not rows:
        return ""
    return "\ncommit dışı kaldı: " + "; ".join(f"{json.dumps(p, ensure_ascii=False)} ({why})" for p, why in rows[:10]) \
        + (f" (+{len(rows) - 10})" if len(rows) > 10 else "") + " — bilerek yaptıysan `bellek commit --onayla <yol>`"


def _commit_restore(args, root: Path) -> int:
    """Doctor'un ya da Stop'un gösterdiği şüpheliyi geri alır; ajan da çalıştırabilir (geri almak güvenlidir: yol
    yalnız güvenilen içeriğe döner, geçmiş silinmez). Önceden önerilen `git checkout`/`git revert` kabuk kapısında
    engelliydi, ajan kendi hatasını geri alamıyordu.
    - Commit'lenmemiş değişiklik: korumalı yol ya da elle değişmiş not HEAD'deki hâline döner (HEAD'de yoksa silinir).
    - Commit'lenmiş bulgu (S-140): açık motor dışı commit kaydındaki yol ya da HEAD'de köken satırıyla tutmayan not
      (D14) güvenilen içeriğe döner (not: köken satırıyla tutan sürüm; korumalı/gizli yol: güvenilen taban), günlüğe
      `geri_al` satırı düşer ve motorun kendi commit'iyle işlenir. Bulgulu commit'in yarım kalmış revert'i önce
      bırakılır; başka bir yarım revert varsa hiçbir şeye dokunulmaz.
    Günlük geri alınmaz: işlenmemiş meşru satırları da silerdi (`git diff` ile incelenir)."""
    import subprocess
    from .. import vcs
    from ..locking import WaitLock, WriteLock
    want = [x.strip().strip("/") for x in args.geri_al]
    now = ctx.utcnow()
    try:
        hist = vcs.history_check(root)
        plan, refused_c = vcs.restore_plan(root, want, hist)
        rv = vcs.revert_in_progress(root)
        if rv:
            flagged = {e["path"] for e in hist if e["kind"] != vcs.TABAN} | {it["path"] for it in plan}
            touched = set(vcs.commit_paths(root, rv))
            if not touched or not touched <= flagged:
                print(f"bellek: yarım kalmış `git revert {rv[:12]}` bulgulu bir commit'in revert'i değil; hiçbir şeye "
                      "dokunulmadı. Kullanıcı terminalde `git revert --continue` ya da `git revert --abort` ile bitirir",
                      file=sys.stderr)
                return 1
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        print(f"bellek: {e}", file=sys.stderr)
        return 1
    planned = [it["path"] for it in plan]
    skip = set(planned) | {p for p, _ in refused_c}
    done, refused, res, still = [], [], None, []
    try:
        with WriteLock(root / ".locks" / "write.lock"):
            if rv:
                vcs.abort_revert(root)
            sus = vcs.working_suspects(root)
            cand = [p for p in (*(p for p, _ in sus["guarded"]), *sus["modified"]) if p not in skip]
            with WaitLock(root / ".locks" / "git.lock", timeout=vcs._lock_wait()):
                for w in want:
                    match = (lambda p: p == w or p.startswith(w + "/"))
                    hit = [p for p in cand if match(p) and vcs.guard_class(p) != "log"]
                    if not hit:
                        if not any(match(p) for p in skip):
                            refused.append(w)
                        continue
                    for p in hit:
                        if vcs._git(root, "cat-file", "-e", f"HEAD:{p}").returncode == 0:
                            r = vcs._git(root, "checkout", "HEAD", "--", p)
                            if r.returncode != 0:
                                print(f"bellek: {p} geri alınamadı: {(r.stderr or r.stdout).strip()[:200]}",
                                      file=sys.stderr)
                                refused.append(p)
                                continue
                        else:
                            (root / p).unlink(missing_ok=True)
                        done.append(p)
            if plan:
                vcs.apply_restore(root, plan)
                try:
                    pol_hash = gate.policy_sha256(root)
                except (OSError, ValueError):
                    pol_hash = "unavailable"
                for it in plan:
                    audit.log_event(root, now, {"turn_id": f"geri-al-{now}", "op": "geri_al", "id": f"geri_al:{it['path']}",
                                                "path": it["path"], "content_hash": "-", "policy_sha256": pol_hash,
                                                "reason": f"commit {it['commit'][:12]}: {it['reason']}"})
                audit.count(root, now, "manual_interventions", kind="geri_al", value=len(plan))
                res = vcs.commit(root, now, args.message or f"bellek: motor dışı değişikliği geri al {' '.join(planned)}",
                                 restored=tuple(it["path"] for it in plan if it["rev"] and it["path"].startswith(
                                     vcs.IMMUTABLE_DIRS)),
                                 deleted=tuple(it["path"] for it in plan if not it["rev"]))
    except LockBusy:
        return ctx.EXIT_LOCK
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        print(f"bellek: geri alınamadı: {e}", file=sys.stderr)
        return 1
    if plan:
        open_now = {e["path"] for e in vcs.history_check(root) if e["kind"] != vcs.TABAN}
        still = [it["path"] for it in plan if it["path"] in open_now or not vcs.restore_landed(root, it)]
    ok = (not plan or (res or {}).get("committed")) and not still
    refused_all = [*refused, *(p for p, _ in refused_c)]
    lines = [f"geri alındı: {' '.join(done + planned)}" if done or planned else "geri alınan yok"]
    if res:
        lines.append(f"commit: {res.get('commit') or res.get('reason')}" + _excluded_text(res))
    if still:
        lines.append(f"hâlâ açık: {' '.join(still)}")
    lines += [f"atlandı: {p} ({why})" for p, why in refused_c]
    if refused:
        lines.append(f"şüpheli değil ya da geri alınamaz (günlük: `git diff` ile incele), atlandı: {' '.join(refused)}")
    ctx._out(args, {"restored": done + planned, "refused": refused_all, "commit": (res or {}).get("commit"),
                "revert_aborted": rv, "open": still}, "\n".join(lines))
    return 0 if (done or planned) and ok and not refused_all else 1


def _commit_onay_metni(root: Path, ok: list, sus: dict, past: list) -> str:
    import subprocess
    satirlar = []
    for w in ok:
        neden = [why for p, why in sus.items() if p == w or p.startswith(w + "/")]
        neden += [f"commit {e['commit'][:12]}: {e['reason']}" for e in past
                  if e["path"] == w or e["path"].startswith(w + "/")]
        satirlar.append(f"• {w}: {'; '.join(neden)[:300] or '-'}")
    try:
        fark = subprocess.run(["git", "-C", str(root), "diff", "--stat", "HEAD", "--", *ok], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        fark = ""
    return ("bellek, korumalı/şüpheli değişikliği commit'e almak için onay istiyor:\n\n" + "\n".join(satirlar)
             + (f"\n\nDeğişiklik özeti:\n{fark[-1500:]}" if fark else "")
             + "\n\nBilerek yaptıysanız onaylayın; bilmiyorsanız reddedin.")


def _commit_duzeyi(sus: dict, past: list) -> str:
    """Onay/izin sisteminin kendisi (politika, motor, başlatıcı, kanca, ajan yapılandırması) PIN; gerisi tek dokunuş."""
    from .. import duzey, vcs
    yollar = [*sus, *(e["path"] for e in past)]
    return duzey.PIN if any(vcs.guard_class(p) not in (None, "log") for p in yollar) else duzey.DUGME


def _commit_uzak_onay(root: Path, now: str, ok: list, sus: dict, past: list, kimlik) -> bool:
    """S-139/S-142: Telegram düğmesi uzak onay açıksa yetmez; bellek'in kendi gönderdiği onay düğmesi istenir. Uzak onay
    kurulmamışsa eski tek düğmeli kanal aynen çalışır (geri uyumluluk)."""
    from .. import uzakonay
    if not uzakonay.etkin():
        if os.path.lexists(uzakonay.AYAR_YOLU):  # kurulu ama güvenilmez: tek düğmeli kanala sessizce düşme
            print(f"bellek: {uzakonay.AYAR_YOLU} güvenilir değil; Telegram'dan commit onayı reddedildi",
                  file=sys.stderr)
            return False
        if not uzakonay._ilk_ad_alani():  # ayar burada gizlenmiş olabilir: "dosya yok" güvenilir bilgi değil
            print("bellek: süreç ilk kullanıcı ad alanında değil (ya da doğrulanamadı), uzak onayın kurulu olup "
                  "olmadığı bilinemiyor; Telegram'dan commit onayı reddedildi", file=sys.stderr)
            return False
        return True
    metin = _commit_onay_metni(root, ok, sus, past)
    try:
        onay_ = uzakonay.sor("bellek — commit onayı", metin,
                             {"tur": "commit_onayla", "yollar": ok, "kimlik": str(kimlik),
                              "duzey": _commit_duzeyi(sus, past)}, root=root)
    except (uzakonay.UzakOnayError, OSError) as e:
        print(f"bellek: uzak onay sorulamadı: {e}", file=sys.stderr)
        return False
    if not onay_:
        print("bellek: commit onayı Telegram'da verilmedi (ret ya da süre doldu)", file=sys.stderr)
        audit.count(root, now, "gate_blocked", reason="approve_channel_remote_denied")
    return onay_


def _ozetler(root: Path, yollar: list[str]) -> dict:
    import hashlib
    out = {}
    for y in yollar:
        try:
            out[y] = hashlib.sha256((root / y).read_bytes()).hexdigest()
        except OSError:
            out[y] = None
    return out


def _bas(root: Path) -> str | None:
    """HEAD'deki ağaç (kimlik): onay beklenirken geçmişe giren değişiklik görülsün. Günlük commit'i de ağacı değiştirir;
    yalnız not ve korumalı yollar karşılaştırılır."""
    from .. import vcs
    r = vcs._git(root, "ls-tree", "HEAD", "--", "notes", "policy.json", "bellek", ".bellek", ".claude", ".git")
    return r.stdout if r.returncode == 0 else None


def _commit_approve(args, root: Path, now: str) -> int:
    """Kullanıcının BİLEREK yaptığı değişikliği commit'e alır: korumalı yapılandırma (politika, günlük, motor,
    kanca, başlatıcı), gizli bilgi taşıyan/taranamayan dosya, motor dışı commit'in HEAD'e soktuğu şüpheli ve
    `taban` (HEAD'in geçmişinde olmayan güvenilen taban: yeni tabanı kabul). Kararı her zaman kullanıcı verir: kendi
    terminali, Run düğmesi, Telegram ya da ajan istediğinde açılan onay sorusu (S-144; yapılandırma dosyasında PIN).
    Notlar: commit'lenmiş D14 bulgusu onaylanabilir (HEAD'deki sürüm günlüğe `adopt` satırıyla yeni köken olur);
    commit'lenmemiş not değişikliği onaylanmaz (`--geri-al`), yeni not `doctor --adopt` ile benimsenir."""
    from .. import vcs
    from ..locking import WriteLock
    kanal = getattr(args, "kanal", None)
    if kanal:
        # Etkileşimsiz insan kanalı (Telegram Çalıştır + onay düğmesi): öneri kanalıyla aynı çıta. Ajan ortamında ya
        # da ajan atası varken RET; ajan kabuğundan kanal bayrağı kabuk kapısında da RET edilir.
        if ctx._agent_env() or ctx._agent_ancestor():
            print("bellek: --onayla için Telegram kanalı ajan oturumundan kullanılamaz", file=sys.stderr)
            audit.count(root, now, "gate_blocked", reason="approve_channel_agent")
            return 1
        if not str(getattr(args, "kimlik", "") or "").isdigit():
            print("bellek: kanal için sayısal --kimlik gerekir", file=sys.stderr)
            return 2
    want = [x.strip().strip("/") for x in args.onayla]
    try:
        hist = vcs.history_check(root)
        bekleyen = set(vcs.tampered(root))
        hist = [e for e in hist if e["path"] not in bekleyen]  # çalışma ağacında ayrıca değişmiş not: önce geri al
        hist += [e for e in vcs.committed_d14(root, want) if e["path"] not in {h["path"] for h in hist} | bekleyen]
        sus = dict(vcs.guarded(root))
        sus.update((p, why) for p, why in vcs.secret_suspects(root, skip=list(sus))
                   if not p.startswith(vcs.IMMUTABLE_DIRS))
    except RuntimeError as e:
        print(f"bellek: {e}", file=sys.stderr)
        return 1
    ok, refused, trusted, past = [], [], [], []
    for w in want:
        hit = [p for p in sus if p == w or p.startswith(w + "/")]
        old = [e for e in hist if e["path"] == w or e["path"].startswith(w + "/")]
        (ok if hit or old else refused).append(w)
        trusted += [p for p in hit if p not in trusted]
        past += [e for e in old if e not in past]
    notes = [w for w in refused if w.startswith(vcs.IMMUTABLE_DIRS) or w + "/" == vcs.IMMUTABLE_DIRS[0]]
    if notes:
        # [@z6fk]: commit'lenmiş not bulgusu onaylanabilir; çalışma ağacındaki değişiklik onaylanmaz (D14).
        print(f"bellek: bu notlarda onaylanacak commit'lenmiş bulgu yok: {notes} — commit'lenmemiş not değişikliğini "
              "`bellek commit --geri-al <yol>` geri alır; düzeltme `bellek write --supersedes <id>` ile yeni kayıttır",
              file=sys.stderr)
    if not ok:
        print(f"bellek: onaylanacak şüpheli yol yok: {refused}", file=sys.stderr)
        return 1
    secili = {p: sus[p] for p in trusted}
    if kanal:
        if not _commit_uzak_onay(root, now, ok, secili, past, getattr(args, "kimlik", "")):
            return 1
    elif not (ctx._interactive_human() or ctx._opencode_user_shell()):
        once = _ozetler(root, trusted), _bas(root)
        if not ctx._insan_onayi(root, now, "bellek — commit onayı", "Ajan şunu soruyor: "
                            + _commit_onay_metni(root, ok, secili, past),
                            {"tur": "commit_onayla", "yollar": ok, "duzey": _commit_duzeyi(secili, past)},
                            "--onayla yalnız kullanıcıdan çalışır (etkileşimli terminal, OpenChamber Run düğmesi ya da "
                            "Telegram); ajan oturumundan reddedildi", "approve_non_interactive"):
            return 1
        if (_ozetler(root, trusted), _bas(root)) != once:
            print("bellek: onay beklenirken içerik değişti; commit atılmadı, yeniden iste", file=sys.stderr)
            return 1
        now = ctx.utcnow()
    try:
        pol_hash = gate.policy_sha256(root)
    except (OSError, ValueError):
        pol_hash = "unavailable"
    closed = vcs.approve_history(root, [e["path"] for e in past]) if past else []
    closed += [e for e in past if e not in closed and e["kind"] == vcs.D14]
    from .. import doctor
    for e in {e["path"]: e for e in closed if e["path"].startswith(vcs.IMMUTABLE_DIRS)}.values():
        if not doctor.kabul_et(root, e["path"], now, e["reason"]):
            print(f"bellek: {e['path']} yeni köken olarak yazılamadı (not yok ya da geçersiz)", file=sys.stderr)
    # İz: kim neyi neden onayladı (günlüğe eklenir, aynı commit'e girer). Neden yalnız desen adı/kuraldır.
    for p, why in [*((p, sus[p]) for p in trusted), *((e["path"], f"commit {e['commit'][:12]}: {e['reason']}")
                                                     for e in closed)]:
        audit.log_event(root, now, {"turn_id": f"onay-{now}", "op": "onay", "id": f"onay:{p}", "path": p,
                                    "content_hash": "-", "policy_sha256": pol_hash, "reason": why})
    audit.count(root, now, "manual_interventions", kind="onay", value=len(trusted) + len(closed))
    # Onay satırları günlüğe EKLENDİ: günlük dosyası da bu commit'e girer (kendi önekini korur).
    try:
        with WriteLock(root / ".locks" / "write.lock"):
            res = vcs.commit(root, now, args.message or f"bellek: kullanıcı onayı {' '.join(ok)}", trusted=trusted)
    except LockBusy:
        return ctx.EXIT_LOCK
    ctx._out(args, {**res, "approved": ok, "refused": refused},
         (res.get("commit") or res["reason"]) + (f"\nonaylandı: {' '.join(ok)}" if ok else "")
         + (f"\nşüpheli değil, atlandı: {' '.join(refused)}" if refused else "") + _excluded_text(res))
    return 0 if res["committed"] and not refused else 1
