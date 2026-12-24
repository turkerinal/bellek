"""Gizli bilgi taraması: kaydın BÜTÜN dize alanları, yeni desenler, yanlış pozitif sınırı.

Belirteç biçimindeki test verisi parçalı birleştirilir; depo tarayıcıları alarm vermesin.
"""

import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from bellek import projects, schema, secretscan, textnorm, vault

from .helpers import NOW, VaultCase, draft, src

GH = "gh" + "p_" + "aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gI3kM5"
AWS = "AK" + "IA" + "QWERTYUIOPASDFGH"
SLACK = "xo" + "xb-" + "123456789012-abcdefGHIJKL"
OPENAI = "s" + "k-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7"
BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"


class Scanner(VaultCase):
    def rejected(self, dr):
        (r,) = self.w(dr)
        self.assertEqual(r.status, "rejected", r)
        self.assertTrue(r.reason.startswith("secret_detected"), r.reason)
        self.assertEqual(self.notes(), [], "reddedilen kayıt diske yazılmamalı")
        return r.reason

    # --- denetimde doğrulanan saldırılar ---------------------------------------------------------

    def test_pattern_field(self):
        reason = self.rejected(draft("Komut ezberlenmemeli", kind="lesson",
                                     extra={"pattern": f"export GH={GH}", "why_wrong": "gizli"}))
        self.assertIn("github_token (pattern)", reason)
        self.assertNotIn(GH, reason, "ret iletisi gizli değeri basmamalı")

    def test_tag_field(self):
        reason = self.rejected(draft("AWS ayarı", extra={"tags": ["aws", AWS]}))
        self.assertIn("aws_access_key (tags[1])", reason)
        self.assertNotIn(AWS, reason)

    def test_source_ref_field(self):
        reason = self.rejected(draft("Slack kanalı", source={"type": "tool", "ref": f"slack:{SLACK}"}))
        self.assertIn("slack_token (source.ref)", reason)

    def test_why_wrong_entity_attribute_and_nested(self):
        self.assertIn("(why_wrong)", self.rejected(draft("x kuralı", kind="lesson",
                                                         extra={"pattern": "p", "why_wrong": f"anahtar {OPENAI}"})))
        self.assertIn("(entity)", self.rejected(draft("bir olgu", entity=GH, attribute="sahibi")))
        self.assertIn("(attribute)", self.rejected(draft("bir olgu", entity="servis", attribute=AWS)))
        self.assertIn("(evidence[0])", self.rejected(draft("kanıtlı olgu", extra={"evidence": [f"kaynak {GH}"]})))
        self.assertIn("(skill.description)", self.rejected(draft(
            "bir yöntem", kind="procedure", extra={"skill": {"name": "a-b", "description": f"t {GH}"}})))

    def test_source_quote_and_body_still_scanned(self):
        self.assertIn("(source.quote)", self.rejected(draft("alıntılı", source={"type": "tool", "ref": "x", "quote": GH})))
        self.assertIn("(body)", self.rejected(draft("gövdeli", body=f"ayrıntı\n{AWS}\n")))

    def test_secret_in_dict_key_not_echoed(self):
        found = secretscan.scan_record({"skill": {GH: "değer"}})
        self.assertEqual(found, [("skill.<anahtar>", "github_token")])
        self.assertNotIn(GH, secretscan.describe(found))

    def test_turkish_suffixed_password_without_separator(self):
        for t in ("şifrem hunter2abc", "Sunucu parolası Gizli!Kapı", "veritabanı şifresi s3cr3tPass'tir",
                  "parolam 'güneşli'", "şifremiz 482913", "my password is hunter2", "şifreyi Xy7#kq9 olarak belirledim",
                  "parolanız: Abc123xyz."):
            self.assertIn("password_phrase", secretscan.scan(t), t)
        self.assertIn("password_phrase", self.rejected(draft("şifrem hunter2abc")))

    def test_url_embedded_credentials(self):
        for t in ("https://kullanici:parola@host/yol", "postgres://app:S3cr3t@db.local:5432/x",
                  "git clone https://ali:tok123@github.com/a/b.git"):
            self.assertIn("url_credentials", secretscan.scan(t), t)
        self.assertIn("url_credentials (text)", self.rejected(draft("depo https://kullanici:parola@host/yol")))

    # --- yanlış pozitif sınırı -----------------------------------------------------------------

    def test_natural_sentences_pass(self):
        ok = ("şifre politikası güncellendi", "parola sıfırlama akışı", "token bütçesi 2000", "secret santa",
              "şifresi 2024'te değişti", "parolaları argon2id ile saklıyoruz", "kullanıcının parolası bcrypt ile saklanır",
              "şifreyi SHA256 ile özetliyoruz", "password reset flow", "password is required", "şifreni kimseyle paylaşma",
              "şifresi en az 12 karakter", "parola uzunluğu 12", "şifresi e-posta ile gelir", "şifresi vault_kv'de duruyor",
              "ssh://git@github.com/a/b", "https://user:${TOKEN}@host/x", "https://ornek.com:8080/yol",
              "şifre: yok", "şifreler 1Password'da")
        for t in ok:
            self.assertEqual(secretscan.scan(t), [], t)
        (r,) = self.w(draft("şifre politikası güncellendi; parola sıfırlama akışı ve token bütçesi 2000"))
        self.assertEqual(r.status, "written", r.reason)

    def test_password_assign_unchanged(self):
        for t in ("password=hunter22", "şifre: abcdef", "api_key = 123456", "token:qwerty1"):
            self.assertIn("password_assign", secretscan.scan(t), t)

    def test_engine_fields_no_false_positive(self):
        # source.hash (sha256 hex), created/valid_from, turn_id ve id'ler desenlere takılmamalı.
        for i in range(300):
            h = "sha256:" + hashlib.sha256(str(i).encode()).hexdigest()
            self.assertEqual(secretscan.scan(h, h[7:]), [], h)
        meta = {"created": NOW, "valid_from": NOW, "turn_id": "cli-2026-11-12T12:00:00Z", "id": "2026-11-12-sifresi-degisti-2",
                "supersedes": ["2026-11-12-parolam-hunter2abc"], "source": {"type": "tool", "ref": "x",
                                                                            "hash": schema.source_hash({"ref": "x"})}}
        self.assertEqual(secretscan.scan_record(meta, ""), [])

    def test_legitimate_records_pass(self):
        rs = self.w(
            draft("Commit mesajları Türkçe yazılır", kind="preference", extra={"tags": ["commit", "dil", "türkçe"]}),
            draft("rm -rf ile kök silinmez", kind="lesson", extra={"pattern": "rm -rf /", "why_wrong": "geri alınamaz"}),
            draft("Sunucu portu 8080", entity="sunucu", attribute="port", source={"type": "tool", "ref": "oturum:abc-123"}),
            draft("Haftalık yedek al", kind="task", extra={"state": "open", "due": "2026-12-01"}),
            draft("Oturum özeti", kind="episode", body="## Dosyalar\n- bellek/vault.py\n- https://ornek.com/x\n"))
        self.assertEqual([r.status for r in rs], ["written"] * 5, [r.reason for r in rs])
        for p in self.notes():
            self.assertEqual(secretscan.scan_record(*vault.frontmatter.parse(p.read_text(encoding="utf-8"))), [], p)

    # --- S-101: CopilotKit/openbot shared/redaction-cases.json (MIT) örneklerinden kapanan açıklar -----

    def test_s101_header_cookie_oauth_env_cases(self):
        jwt = "ey" + "JhbGciOihbGciOihbGciOi.ey" + "JzdWIiOizdWIiOizdWIiOi.Sfl9xQ"
        hex64 = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
        cases = {
            "Error: request failed with Authorization: " + "Bea" + "rer oba_Zq3Kp8xZq3Kp8xZq3Kp8xZq3Kp8x": "bearer_token",
            f"Error: token {jwt} expired": "jwt",
            f"/api/v2/sessions/{jwt}": "jwt",
            "http://127.0.0.1:1455/auth/callback?" + "co" + "de=ac_Synthetic.Code&state=xyz123": "oauth_url_secret",
            "[oauth] callback http://127.0.0.1:43117/callback?" + "co" + "de=4/0AeanS9kLm2S9kLm2": "oauth_url_secret",
            "Cook" + "ie: better-auth.session_token=abc; theme=dark": "session_cookie",
            "Set-Cook" + "ie: better-auth.session_token=abc123.def456; Path=/; HttpOnly": "session_cookie",
            "KEY_ENCRYPTION_" + f"KEY: {hex64}": "env_key_assign",
            "KEY_ENCRYPTION_" + "KEY=Qm9vYmFyQm9vYmFyQm9vYmFyQm9vYmFy==": "env_key_assign",
            "export WORKER_SHARED_" + "SECRET='two words'": "password_assign",
            "BETTER_AUTH_" + 'SECRET="correct horse battery staple"': "password_assign",
            "sec" + f"ret {hex64} rejected": "secret_hex",
        }
        for text, name in cases.items():
            self.assertIn(name, secretscan.scan(text), text)
        self.assertIn("session_cookie (text)", self.rejected(draft("Cook" + "ie: sid=Kd8fJ2Kd8fJ2; theme=dark")))

    def test_s101_new_patterns_no_false_positive(self):
        ok = ("Bearer authentication kullanılır", "Authorization: Bearer ${TOKEN}", "Authorization: Bearer <token>",
              "Cookie: theme=dark; lang=tr", "Cookie başlığında session_id taşınır", "SSH_KEY=~/.ssh/id_ed25519",
              "SORT_KEY=name", "PRIMARY_KEY: id", "callback?code=XYZ",
              "?code=<kod>", "secret santa 2026", "commit 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b",
              "token bütçesi 2000", "SECRET='$X'", "parola='<yok>'", "https://ornek.com/ara?q=kodlama&code=tr",
              # CopilotKit örneklerindeki temiz satırlar (seçme).
              "[start] model anthropic, signed in with a subscription",
              "req_5f0d6c0e-2f1a-4a53-9d51-6f3d6b1f6f10",
              "https://my.open.bot/api/v2/organizations/default/deployment",
              "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)")
        for t in ok:
            self.assertEqual(secretscan.scan(t), [], t)

    # --- diğer yazım yolları -------------------------------------------------------------------

    def test_projects_registry_scanned(self):
        with self.assertRaises(ValueError) as cm:
            projects.add(self.root, "proje-a", [str(self.tmp / "a")], f"Proje {GH}", NOW)
        self.assertIn("github_token (title)", str(cm.exception))
        self.assertNotIn(GH, str(cm.exception))
        self.assertEqual(list((self.root / "projects").glob("*.md")), [])
        projects.add(self.root, "proje-a", [str(self.tmp / "a")], "Proje A", NOW)

    def test_cli_pattern_and_ref_rejected(self):
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        env.pop("CLAUDECODE", None)

        def run(*args):
            return subprocess.run([sys.executable, str(BIN), *args], capture_output=True, text=True, timeout=60,
                                  env=env, stdin=subprocess.DEVNULL)

        r = run("write", "--kind", "lesson", "--text", "kural", "--pattern", GH, "--why-wrong", "x",
                "--source-type", "tool", "--ref", f"slack:{SLACK}", "--tag", AWS)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        out = r.stdout + r.stderr
        for name in ("github_token (pattern)", "slack_token (source.ref)", "aws_access_key (tags[0])"):
            self.assertIn(name, out)
        for s in (GH, SLACK, AWS):
            self.assertNotIn(s, out)
        self.assertEqual(self.notes(), [])
        r = run("projects", "add", "proje-b", "--path", str(self.tmp / "b"), "--title", f"https://u:{OPENAI}@h/x")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertNotIn(OPENAI, r.stdout + r.stderr)

    def test_serve_style_nested_source(self):
        # serve, kaynak sözlüğünü olduğu gibi geçirir: bilinmeyen alt alan da taranır.
        dr = vault.Draft(kind="fact", text="uzak kayıt", source={**src(), "note": json.dumps({"k": GH})})
        self.assertIn("(source.note)", self.rejected(dr))


class KacirilanBicimler(unittest.TestCase):
    """Telegram anahtarı, kısa kod, biçimsiz rastgele dizi, kapanmamış özel blok."""

    TG = "1234567" + "890:" + "AA" + "h3Kd8fJ2mQ9xLpW4vNz7RtYb1CsGe5UoI"
    RAST = "Kd8fJ2mQ9xLp" + "W4vNz7RtYb1CsGe5"

    def test_telegram(self):
        for s in (self.TG, f"https://api.telegram.org/bot{self.TG}/getMe", f"anahtar {self.TG}, bunu kullan"):
            self.assertIn("telegram_token", secretscan.scan(s, level="kesin"), s[:20])
        self.assertEqual(secretscan.scan("saat 1234567890:kısa", level="kesin"), [])

    def test_kod(self):
        for s in ("pin kodum 4821", "PIN: 4821", "pin'im 4821", "pin kodum şu: 4821", "şifrem 4821", "doğrulama kodum 482913",
                  "my pin is 4821", "pin kodu 4821", "pin kodum 2019"):
            self.assertIn("pin_code", secretscan.scan(s), s)
        for s in ("4 haneli pin kodu gelir", "pin kodu 2026'da değişti", "pin kodu 2026 yılında", "onay kodu 4 hanelidir", "pin 13 çıkışı",
                  "kodum 4821 satır oldu", "spin 4821", "pin kodum 4821px", "şifrem 2026-12-24 günü değişti", "hata kodu 4821"):
            self.assertNotIn("pin_code", secretscan.scan(s), s)

    def test_rastgele(self):
        for s in (self.RAST, f"anahtar:{self.RAST}", f"X={self.RAST}", "k3j9x2m7q4w8z1n5b6v0t3r9y2p8"):
            self.assertIn("random_token", secretscan.scan(s), s)
        gecer = (hashlib.sha1(b"x").hexdigest(), hashlib.sha256(b"x").hexdigest(), hashlib.sha256(b"x").hexdigest().upper(),
                 "0b5f3f1e-7c1d-4a53-9a3e-2f0f6a1b2c3d", "ses_" + self.RAST, "update-" + self.RAST, "sha512-" + self.RAST + "==",
                 "AndroidManifest2026BuildConfig", "https://drive.google.com/file/d/" + self.RAST, f"https://x.dev/a?v={self.RAST}",
                 "/tmp/" + self.RAST, "muvaffakiyetsizlestiricilestiriveremeyebileceklerimizdenmissinizcesine")
        for s in gecer:
            self.assertNotIn("random_token", secretscan.scan(s), s)

    def test_sezgiseller_kesin_duzeyde_yok(self):
        self.assertEqual(secretscan.scan("pin kodum 4821", self.RAST, level="kesin"), [])

    def test_maskeleme(self):
        out = secretscan.redact(f"önce {self.TG} sonra {self.RAST} ve pin kodum 4821 bitti")
        for gizli in (self.TG, self.RAST, "4821"):
            self.assertNotIn(gizli, out)
        self.assertTrue(out.endswith("bitti"))

    def test_kapanmamis_ozel_blok(self):
        self.assertEqual(textnorm.strip_private("a <private>b\nc"), ("a [özel içerik çıkarıldı]", 1))
        self.assertEqual(textnorm.strip_private("a <private>b</private> c <PRIVATE>d"),
                         ("a [özel içerik çıkarıldı] c [özel içerik çıkarıldı]", 2))
        self.assertEqual(textnorm.strip_private("etiketin adı `<private>` olur"), ("etiketin adı `<private>` olur", 0))
