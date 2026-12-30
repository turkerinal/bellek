"""Denetim bulgusu 10: tur sonu (ve her motor commit'i) içerik taramadan her şeyi alıyordu.

Yeni/değişmiş dosyanın eklenen içeriği taranır; eşleşen, adı tehlikeli ya da boyut sınırını aşan dosya commit'e
girmez, Stop yol başına bir kez uyarır (değer basılmaz), `secret_blocked` sayılır, doctor bildirir. Kullanıcının
yolu `.gitignore` ya da `bellek commit --onayla <yol>`. Kaynak kod/test/belge yanlış alarm vermez (yalnız
biçimli belirteçler); elle yazılan pinned/ bütün desenlerle taranır.

Belirteç biçimindeki test verisi parçalı birleştirilir; depo tarayıcıları alarm vermesin."""

import json
from pathlib import Path
from unittest import mock

from bellek import audit, cli, doctor, filescan, secretscan, vcs

from .helpers import NOW, draft, tamper_warned
from .test_guard import head, run_cli, stop
from .test_vcs import VcsCase, git

GH = "gh" + "p_" + "aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gI3kM5"
AWS = "AK" + "IA" + "QWERTYUIOPASDFGH"
PEM = "-----BEGIN " + "OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH PRIVATE KEY-----\n"


def put(root, rel, data):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))  # Windows: cp1252 değil, UTF-8/LF
    return p


def tracked(root):
    return set(git(root, "ls-files").splitlines())


def secret_counter(root):
    return sum(c.get("value", 1) for c in audit.read_counters(root) if c["name"] == "secret_blocked")


class FileRules(VcsCase):
    def test_names(self):
        for rel in ("id_rsa", "x/id_ed25519", "a.pem", "srv.KEY", ".env", "app/.env.local", "c.p12",
                    "credentials.json", "credentials-prod.json", "client_secret_1.json"):
            self.assertTrue(filescan.dangerous_name(rel), rel)
        for rel in ("id_rsa.pub", ".env.example", "env.md", "keys.md", "notes/2026/11/a.md", "pem.txt"):
            self.assertIsNone(filescan.dangerous_name(rel), rel)

    def test_levels(self):
        self.assertEqual(secretscan.scan("password = 'hunter2abc'", level="kesin"), [])
        self.assertIn("password_assign", secretscan.scan("password = 'hunter2abc'"))
        self.assertEqual(secretscan.scan(f"x {GH}", level="kesin"), ["github_token"])
        self.assertEqual(filescan.level_for("pinned/Core.md"), "tam")
        self.assertEqual(filescan.level_for(".env"), "tam")
        self.assertEqual(filescan.level_for("docs/a.md"), "kesin")

    def test_added_lines_only(self):
        base = f"eski {GH}\n".encode()
        self.assertIsNone(filescan.reason("a.txt", base + b"yeni satir\n", new=False, base=base))
        self.assertIn("aws_access_key", filescan.reason("a.txt", b"x\n" + AWS.encode() + b"\n", new=False, base=b"x\n"))


class Utf16(VcsCase):
    """Windows PowerShell'in varsayılan UTF-16 çıktısı NUL taşır: ikili sayılıp taranmadan geçmemeli."""

    def test_utf16_belirtec_yakalanir(self):
        for veri in ((f"token {GH}\r\n").encode("utf-16"),          # BOM'lu (Out-File, `>`)
                     (f"token {GH}\r\n").encode("utf-16-le"),       # BOM'suz
                     (f"token {GH}\r\n").encode("utf-16-be")):
            with self.subTest(veri[:4]):
                self.assertIn("github_token", filescan.reason("notlar/cikti.txt", veri, new=True) or "")
        base = "eski satir\r\n".encode("utf-16")
        self.assertIsNone(filescan.reason("a.txt", base + "yeni\r\n".encode("utf-16-le"), new=False, base=base))
        self.assertIn("github_token", filescan.reason("a.txt", base + f"{GH}\r\n".encode("utf-16-le"),
                                                      new=False, base=base) or "")

    def test_gercek_ikili_hala_taranmaz(self):
        self.assertIsNone(filescan.reason("img/a.png", b"\x89PNG\r\n\x1a\n\x00\x00" + bytes(range(256)) * 4, new=True))
        self.assertIsNone(filescan.utf16_text(b"\x89PNG\r\n\x1a\n\x00\x00" + bytes(range(256)) * 4))

    def test_utf16_dosya_commit_edilmez(self):
        put(self.root, "notlar/ps.txt", (f"$env:TOKEN = {GH}\r\n").encode("utf-16"))
        stop(self.root)
        self.assertNotIn("notlar/ps.txt", tracked(self.root))


class SecretCommit(VcsCase):
    def setUp(self):
        super().setUp()
        self.w(draft("Sunucu portu 2222 zeplin."))
        vcs.init(self.root, NOW)

    def test_token_file_excluded_warned_once_counted_doctor(self):
        put(self.root, "deneme/oc-test.txt", f"deneme\nexport GH={GH}\n")
        put(self.root, "deneme/temiz.txt", "zararsız\n")
        out = stop(self.root)
        self.assertTrue(tamper_warned(out), out)
        self.assertIn('"deneme/oc-test.txt" (pattern: github_token)', out["systemMessage"])
        self.assertIn("--onayla", out["systemMessage"])
        self.assertIn(".gitignore", out["systemMessage"])
        self.assertNotIn(GH, out["systemMessage"], "gizli değer iletiye girmez")
        self.assertEqual(secret_counter(self.root), 1)
        again = stop(self.root)
        self.assertFalse(tamper_warned(again), "yol başına oturumda bir kez")
        self.assertEqual(secret_counter(self.root), 1)
        self.assertIn("deneme/temiz.txt", tracked(self.root), "diğer değişiklikler commit edildi")
        self.assertNotIn("deneme/oc-test.txt", tracked(self.root))
        rep = doctor.check(self.root, NOW)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("gizli bilgi" in e and "deneme/oc-test.txt" in e for e in rep["errors"]), rep["errors"])
        self.assertNotIn(GH, json.dumps(rep, ensure_ascii=False))
        self.assertEqual(rep["info"]["counters"].get("secret_blocked"), 1)
        self.assertNotIn(GH, "\n".join(p.read_text(encoding="utf-8") for p in (self.root / "log").glob("counters*.jsonl")))

    def test_new_pattern_in_same_file_warned_again(self):
        put(self.root, "a.txt", f"{GH}\n")
        self.assertTrue(tamper_warned(stop(self.root)), stop(self.root))
        put(self.root, "a.txt", f"{GH}\n{AWS}\n")
        out = stop(self.root)
        self.assertTrue(tamper_warned(out), out)
        self.assertIn("aws_access_key", out["systemMessage"])

    def test_dangerous_names_and_env_template(self):
        put(self.root, ".env", "DB_PASSWORD=hunter2abc\n")
        put(self.root, "keys/id_rsa", PEM)
        put(self.root, "certs/srv.pem", "herhangi\n")
        put(self.root, "app.p12", b"\x30\x82\x00\x01\x00ikili")
        put(self.root, ".env.example", "DB_PASSWORD=\nAPI_URL=http://localhost\n")
        out = stop(self.root)
        self.assertTrue(tamper_warned(out), out)
        for rel in (".env", "keys/id_rsa", "certs/srv.pem", "app.p12"):
            self.assertIn(json.dumps(rel), out["systemMessage"])
        self.assertNotIn("hunter2abc", out["systemMessage"])
        stop(self.root)
        t = tracked(self.root)
        self.assertIn(".env.example", t)
        self.assertFalse(t & {".env", "keys/id_rsa", "certs/srv.pem", "app.p12"})

    def test_binary_without_dangerous_name_committed(self):
        put(self.root, "img/a.png", b"\x89PNG\r\n\x1a\n\x00\x00" + bytes(range(256)) * 4)
        self.assertFalse(tamper_warned(stop(self.root)))
        self.assertIn("img/a.png", tracked(self.root))

    def test_modified_binary_with_dangerous_name_flagged_and_benign_allowed(self):
        put(self.root, "client.p12", b"\x30\x82\x00\x01\x00v1")
        put(self.root, "img/b.png", b"\x89PNG\r\n\x1a\n\x00\x00v1")
        with mock.patch.object(cli.context, "_interactive_human", return_value=True):
            self.assertEqual(run_cli("commit", "--onayla", "client.p12", "--vault", str(self.root)), 0)
        self.assertIn("client.p12", tracked(self.root))
        self.assertIn("img/b.png", tracked(self.root))
        # Modify both tracked binary files
        put(self.root, "client.p12", b"\x30\x82\x00\x01\x00v2")
        put(self.root, "img/b.png", b"\x89PNG\r\n\x1a\n\x00\x00v2")
        suspects = dict(vcs.secret_suspects(self.root))
        self.assertIn("client.p12", suspects)
        self.assertIn("*.p12", suspects["client.p12"])
        self.assertNotIn("img/b.png", suspects)
        self.assertIsNotNone(filescan.reason("client.p12", b"\x30\x82\x00\x01\x00v2", new=False, base=b"\x30\x82\x00\x01\x00v1"))
        self.assertIsNone(filescan.reason("img/b.png", b"\x89PNG\r\n\x1a\n\x00\x00v2", new=False, base=b"\x89PNG\r\n\x1a\n\x00\x00v1"))


    def test_big_file_fail_closed_warning_not_error(self):
        with mock.patch.object(filescan, "MAX_BYTES", 1024):
            put(self.root, "buyuk.log.txt", "x" * 4096)
            out = stop(self.root)
            self.assertTrue(tamper_warned(out), out)
            self.assertIn("not scanned", out["systemMessage"])
            self.assertFalse(tamper_warned(stop(self.root)))
            put(self.root, "buyuk.log.txt", "x" * 9000)  # büyüyen dosya her turda yeniden uyarmaz
            self.assertFalse(tamper_warned(stop(self.root)))
            self.assertNotIn("buyuk.log.txt", tracked(self.root))
            rep = doctor.check(self.root, NOW)
            self.assertTrue(any("taranamayan" in w and "buyuk.log.txt" in w for w in rep["warnings"]), rep["warnings"])
            self.assertFalse(any("buyuk.log.txt" in e for e in rep["errors"]), rep["errors"])

    def test_source_code_tests_docs_no_false_positive(self):
        # Geliştirme dosyaları: regex desenleri, parçalı test belirteçleri, belgedeki örnek URL/parola.
        put(self.root, "dev/secretscan_kopya.py", Path(secretscan.__file__).read_text(encoding="utf-8"))
        put(self.root, "dev/test_x.py", 'GH = "gh" + "p_" + "aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gI3kM5"\n'
                                         'password = "hunter2abc"\nTOKEN = os.environ["TOKEN_VALUE"]\n')
        put(self.root, "docs/kurulum.md", "Bağlantı: `postgres://user:password@localhost:5432/db`\n"
                                          "şifrem 'güneş' örnektir; api_key: ornek-degerim\n")
        self.assertFalse(tamper_warned(stop(self.root)))
        self.assertTrue({"dev/secretscan_kopya.py", "dev/test_x.py", "docs/kurulum.md"} <= tracked(self.root))

    def test_pinned_scanned_with_all_patterns(self):
        put(self.root, "pinned/Core.md", "# Core\n\n- veritabanı parolam: Gizli!Kapı9\n")
        put(self.root, "pinned/Threads.md", f"# T\n\n- {GH}\n")
        out = stop(self.root)
        self.assertTrue(tamper_warned(out), out)
        self.assertIn('"pinned/Core.md" (pattern: password_phrase)', out["systemMessage"])
        self.assertIn('"pinned/Threads.md" (pattern: github_token)', out["systemMessage"])
        self.assertNotIn("Gizli!Kapı9", out["systemMessage"])
        stop(self.root)
        self.assertFalse(tracked(self.root) & {"pinned/Core.md", "pinned/Threads.md"})

    def test_log_tail_second_defense(self):
        # Biçimce geçerli günlük satırına Bash ile eklenmiş belirteç: guarded geçer, içerik taraması yakalar.
        log = next((self.root / "log").glob("????-??-??.jsonl"))
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": NOW, "turn_id": "t", "op": "gate", "id": "gate:x", "path": f"/tmp/{GH}",
                                "content_hash": "-", "policy_sha256": "y"}) + "\n")
        rel = log.relative_to(self.root).as_posix()
        self.assertEqual(vcs.guarded(self.root), [])
        self.assertEqual(dict(vcs.secret_suspects(self.root)), {rel: "pattern: github_token"})

    def test_engine_write_commit_also_scans(self):
        # `bellek write`'ın commit'i yalnız kendi yolunu değil çalışma ağacının tamamını alır: aynı tarama uygulanır.
        put(self.root, "sizinti.txt", f"{AWS}\n")
        (r,) = self.w(draft("Yeni kayıt zeplin.", source={"type": "tool", "ref": "t:2"}))
        res = vcs.commit(self.root, NOW, "bellek: write")
        self.assertTrue(res["committed"])
        self.assertEqual(res["secret"], [("sizinti.txt", "pattern: aws_access_key")])
        self.assertIn(r.path, tracked(self.root))
        self.assertNotIn("sizinti.txt", tracked(self.root))

    def test_staged_secret_unstaged(self):
        put(self.root, "a.txt", f"{GH}\n")
        git(self.root, "add", "a.txt")
        put(self.root, "b.txt", "x\n")
        res = vcs.commit(self.root, NOW, "x")
        self.assertTrue(res["committed"], res)
        self.assertNotIn("a.txt", tracked(self.root))

    def test_gitignore_path(self):
        put(self.root, ".env", "DB_PASSWORD=hunter2abc\n")
        gi = self.root / ".gitignore"
        gi.write_text(gi.read_text(encoding="utf-8") + ".env\n", encoding="utf-8", newline="")
        self.assertFalse(tamper_warned(stop(self.root)))
        self.assertIn(".gitignore", tracked(self.root))
        self.assertNotIn(".env", tracked(self.root))
        self.assertEqual(vcs.secret_suspects(self.root), [])

    def test_onayla_commits_and_later_edits_scan_added_lines(self):
        put(self.root, "conf/prod.txt", f"anahtar {GH}\n")
        self.assertTrue(tamper_warned(stop(self.root)), stop(self.root))
        with mock.patch.object(cli.context, "_interactive_human", return_value=True):
            self.assertEqual(run_cli("commit", "--onayla", "conf/prod.txt", "--vault", str(self.root)), 0)
        self.assertIn(GH.encode(), head(self.root, "conf/prod.txt"))
        rows = [r for r in audit.iter_log(self.root) if r.get("op") == "onay"]
        self.assertEqual([(r["path"], r["reason"]) for r in rows], [("conf/prod.txt", "pattern: github_token")])
        # Onaylanmış değer dosyaya her dokunuşta yeniden alarm vermez; yeni eklenen belirteç verir.
        put(self.root, "conf/prod.txt", f"anahtar {GH}\nyorum\n")
        self.assertEqual(vcs.secret_suspects(self.root), [])
        put(self.root, "conf/prod.txt", f"anahtar {GH}\n{AWS}\n")
        self.assertEqual(dict(vcs.secret_suspects(self.root)), {"conf/prod.txt": "pattern: aws_access_key"})

    def test_onayla_refused_for_agent(self):
        put(self.root, ".env", "X=1\n")
        with mock.patch.object(cli.context, "_interactive_human", return_value=False):
            self.assertEqual(run_cli("commit", "--onayla", ".env", "--vault", str(self.root)), 1)
        self.assertNotIn(".env", tracked(self.root))

    def test_onayla_telegram_kanali(self):
        # Telegram Çalıştır + onay düğmesi: terminal yok ama ajan ortamı/atası da yok -> kabul; ajan ortamında RET.
        put(self.root, ".env", "X=1\n")
        with mock.patch.object(cli.context, "_interactive_human", return_value=False), \
                mock.patch.object(cli.context, "_agent_env", return_value=True):
            self.assertEqual(run_cli("commit", "--onayla", ".env", "--kanal", "telegram", "--kimlik", "42",
                                     "--vault", str(self.root)), 1)
        self.assertNotIn(".env", tracked(self.root))
        with mock.patch.object(cli.context, "_interactive_human", return_value=False), \
                mock.patch.object(cli.context, "_agent_env", return_value=False), \
                mock.patch.object(cli.context, "_agent_ancestor", return_value=None), \
                mock.patch("bellek.uzakonay._ilk_ad_alani") as ilk:
            # Ad alanı testi koşan ortamın özelliğidir (kapsayıcı, bwrap): iki durum da açıkça kurulur. Gerçek ölçüm:
            # tests/test_uzak_onay_guven.py. Yalıtılmış ad alanında root'a ait onay ayarı gizlenmiş olabilir -> RET.
            ilk.return_value = False
            self.assertEqual(run_cli("commit", "--onayla", ".env", "--kanal", "telegram", "--kimlik", "42",
                                     "--vault", str(self.root)), 1)
            self.assertNotIn(".env", tracked(self.root))
            ilk.return_value = True
            self.assertEqual(run_cli("commit", "--onayla", ".env", "--kanal", "telegram", "--vault", str(self.root)), 2)
            self.assertEqual(run_cli("commit", "--onayla", ".env", "--kanal", "telegram", "--kimlik", "42",
                                     "--vault", str(self.root)), 0)
        self.assertIn(".env", tracked(self.root))

    def test_new_note_with_token_not_committed(self):
        # Kayıt yazımı zaten reddeder; Bash ile not dosyasına sonradan eklenen belirteç ikinci savunmaya takılır.
        (r,) = self.w(draft("Başka kayıt zeplin.", source={"type": "tool", "ref": "t:3"}))
        p = self.root / r.path
        p.write_text(p.read_text(encoding="utf-8") + f"\n{GH}\n", encoding="utf-8", newline="")
        res = vcs.commit(self.root, NOW, "x")
        self.assertNotIn(r.path, tracked(self.root))
        self.assertIn(r.path, res["unlogged"], "özeti tutmayan not: köken denetimi önce yakalar")
