"""Oturumun "değişen dosyalar" listesi (otomatik episode) yalnız yol taşır; düzenleme parçasının metni girmez."""

from bellek import session
from bellek.hosts import hook

from .helpers import NOW, VaultCase


class OturumDosyaListesi(VaultCase):
    def test_duzenleme_parcasi_metni_dosya_sayilmaz(self):
        # agy düzenleme öğesinde `Target` eski metindir; snake_case'e çevrilince yol alanı adıyla (`target`) çakışır.
        ti = {"file_path": "/tmp/proje/ayar.py",
              "edits": [{"target": "    # Etkin birim yeniden başlatılır.", "replacement": "x"},
                        {"target": "def yukle() -> dict:\n    return {}", "replacement": "y"}]}
        hook.handle("claude", self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "d1", "prompt": "ayarı düzelt"},
                    None, NOW)
        hook.handle("claude", self.root, {"hook_event_name": "PostToolUse", "session_id": "d1", "tool_name": "Edit",
                                          "tool_input": ti}, None, NOW)
        st = session.load(self.root, session.session_key("d1"))
        self.assertEqual(st.get("edits"), ["/tmp/proje/ayar.py"])
        # Kapı adayları daraltılmadı: korunan yol denetimi her değeri görmeye devam eder.
        self.assertIn("    # Etkin birim yeniden başlatılır.", hook.edit_targets(ti))

    def test_yol_benzeri(self):
        self.assertTrue(hook._plausible_path("/home/user/proje/x y.md"))
        self.assertTrue(hook._plausible_path("notes/2026/12/a.md"))
        for bad in ("", "    x = 1", "a\nb", "x.py ", "a\r"):
            self.assertFalse(hook._plausible_path(bad), bad)
