"""sudo kapısı: yalnız veri alan heredoc gövdesindeki `sudo` metni çağrı sayılmaz; kod taşıyan heredoc yine RET."""
import unittest

from bellek import yetki

S = "su" + "do"
IZIN = ["paket-onbellek"]


class HeredocVeriTest(unittest.TestCase):
    def gecer(self, betik):
        self.assertIsNone(yetki.check(betik, IZIN)[0], betik)

    def ret(self, betik):
        self.assertIsNotNone(yetki.check(betik, IZIN)[0], betik)

    def test_veri_heredoc_gecer(self):
        self.gecer(f"cat > a.md <<'EOF'\n{S} pacman -S x\nEOF")
        self.gecer(f"cat > a.md <<EOF\nÇalıştırın: {S} sh betik\n{S} sh betik\nEOF")
        self.gecer(f"git commit -F - <<'EOF'\n{S} kapısı düzeltildi\nEOF")
        self.gecer(f"cat > a.md <<'EOF'\n{S} x\nEOF\ngit add a.md && git commit -qm m")
        self.gecer(f"tee a.md >/dev/null <<-'EOF'\n\t{S} x\n\tEOF")

    def test_kod_heredoc_ret(self):
        self.ret(f"bash <<'EOF'\n{S} rm -rf /x\nEOF")
        self.ret(f"cat <<EOF | sh\n{S} rm x\nEOF")
        self.ret(f"ssh host <<'EOF'\n{S} rm x\nEOF")
        self.ret(f"cat > a <<EOF\n$({S} rm x)\nEOF")
        self.ret(f"cat > a <<'EOF'\nx\nEOF\n{S} rm x")

    def test_yazilip_calistirilan_dosya_ret(self):
        self.ret(f"cat > s.sh <<'EOF'\n{S} rm x\nEOF\nbash s.sh")
        self.ret(f"cat > s.sh <<'EOF'\n{S} rm x\nEOF\nchmod +x s.sh && ./s.sh")
        self.ret(f"cat > s.sh <<'EOF'\n{S} rm x\nEOF\n. ./s.sh")
        self.ret(f"cat > s.sh <<'EOF'\n{S} rm x\nEOF\n/bin/sh s.sh")

    def test_sifre_besleme_heredoc_kodda_ret(self):
        self.ret(f"bash <<'EOF'\necho p | {S} -S rm x\nEOF")


S = "su" + "do"  # S-162 testleri: sözcük test kaynağında da çağrı gibi görünmesin
IZIN = ["yetim-paketler", "paket-onbellek"]


class PythonMetniCagriDegil(unittest.TestCase):
    """S-162: Python kodundaki METİN sudo çağrısı değildir; yalnız kodun gerçekten başlattığı alt süreç denetlenir."""

    def red(self, b):
        return bool(yetki.check(b, IZIN, direct_ok=True)[0])

    def test_yanlis_alarmlar_gecer(self):
        surum_notu = ("cd /p && sed -i 's/a/b/' pyproject.toml && sed -i 's/c/d/' x.py && python3 - <<'EOF'\n"
                      "from pathlib import Path\n"
                      "p = Path('CHANGELOG.md'); s = p.read_text()\n"
                      f"s = s.replace('# X', \"\"\"# X\n- the `bellek yetki` {S}ers catalog stays\n\"\"\", 1)\n"
                      f"t = \"a \\\"b\\\" `bellek yetki` {S}ers\"\n"
                      "p.write_text(s)\nEOF\ngit add -A && git commit -qm x")
        for b in (surum_notu, f"python3 -c \"print('{S} yok')\"", f"sed -i s/a/b/ x && python3 -c \"x = '{S} pacman'\"",
                  f"sed -i a x && python3 - <<'EOF'\nt = '{S}ers catalog'\nEOF",
                  f"python3 -c \"x = {{'a': '{S} pacman -Syu'}}\""):
            self.assertFalse(self.red(b), b)

    def test_gercek_cagrilar_durur(self):
        for b in (f"{S} pacman -Syu",
                  f"python3 -c \"import subprocess; subprocess.run(['{S}', 'pacman', '-Syu'])\"",
                  f"python3 -c \"import os; os.system('{S} rm -rf /x')\"",
                  f"python3 -c \"exec('import os; os.system(1)'); x = '{S} ls'\"",
                  f"sed -i a x && python3 - <<'EOF'\nimport subprocess\nsubprocess.run(['{S}', 'ls'])\nEOF",
                  f"bash -c '{S} ls'", f"cat <<'EOF' | bash\n{S} ls\nEOF", f"{S} python3 -c \"print(1)\""):
            self.assertTrue(self.red(b), b)

    def test_heredoc_sahipleri(self):
        self.assertEqual(yetki._heredoc_sahipleri("cd x && sed -i a b && python3 - <<'EOF'"), [["python3"]])
        self.assertEqual(yetki._heredoc_sahipleri("cat <<'A' | node && python3 - <<'B'"), [["cat", "node"], ["python3"]])


if __name__ == "__main__":
    unittest.main()
