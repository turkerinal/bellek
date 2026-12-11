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


if __name__ == "__main__":
    unittest.main()
