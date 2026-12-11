"""stdio ↔ Streamable HTTP MCP köprüsü: başlıkta gizli anahtarı dosyadan okuyamayan CLI'lar (agy) için.

CLI köprüyü stdio MCP sunucusu olarak başlatır; köprü her JSON-RPC iletisini uzak uca POST eder, yanıtı (düz JSON ya
da SSE akışı) satır satır stdout'a yazar. Anahtar `{file:…}`/`{env:…}` başvurusundan her başlatmada okunur; hiçbir
ayar dosyasına düz yazılmaz. `Mcp-Session-Id` ve `MCP-Protocol-Version` taşınır. Uzun araç çağrıları birbirini
beklemesin diye her istek kendi iş parçacığında koşar. HTTP hatasında kimlikli isteğe JSON-RPC hata yanıtı döner
(istemci asılı kalmaz). Sunucunun kendiliğinden ileti gönderdiği GET akışı desteklenmez (araç çağrıları için
gerekmez). Yalnız standart kütüphane.
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request


class Kopru:
    def __init__(self, url: str, basliklar: dict, cikis=None, zaman_asimi: float = 3600.0):
        self.url, self.basliklar, self.zaman_asimi = url, dict(basliklar), zaman_asimi
        self.cikis = cikis or sys.stdout
        self.kilit = threading.Lock()
        self.oturum: str | None = None
        self.surum: str | None = None
        self.isler: list[threading.Thread] = []

    def _yaz(self, ileti) -> None:
        satir = json.dumps(ileti, ensure_ascii=False, separators=(",", ":"))
        with self.kilit:
            self.cikis.write(satir + "\n")
            self.cikis.flush()

    def _hata(self, kimlik, mesaj: str) -> None:
        if kimlik is not None:
            self._yaz({"jsonrpc": "2.0", "id": kimlik, "error": {"code": -32000, "message": mesaj[:500]}})

    def _istek(self, ham: str, ileti) -> None:
        kimlik = ileti.get("id") if isinstance(ileti, dict) else None
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **self.basliklar}
        if self.oturum:
            h["Mcp-Session-Id"] = self.oturum
        if self.surum:
            h["MCP-Protocol-Version"] = self.surum
        req = urllib.request.Request(self.url, data=ham.encode("utf-8"), headers=h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.zaman_asimi) as r:
                if r.headers.get("Mcp-Session-Id"):
                    self.oturum = r.headers["Mcp-Session-Id"]
                tur = (r.headers.get("Content-Type") or "").lower()
                if "text/event-stream" in tur:
                    self._sse(r)
                else:
                    govde = r.read().decode("utf-8", "replace").strip()
                    if govde:
                        self._gonder(json.loads(govde))
        except urllib.error.HTTPError as e:
            e.close()
            self._hata(kimlik, f"MCP köprüsü: uzak uç HTTP {e.code}")
        except (urllib.error.URLError, OSError, ValueError) as e:
            self._hata(kimlik, f"MCP köprüsü: uzak uca ulaşılamadı ({type(e).__name__})")

    def _gonder(self, veri) -> None:
        for ileti in (veri if isinstance(veri, list) else [veri]):
            if isinstance(ileti, dict):
                sonuc = ileti.get("result")
                if isinstance(sonuc, dict) and isinstance(sonuc.get("protocolVersion"), str):
                    self.surum = sonuc["protocolVersion"]
            self._yaz(ileti)

    def _sse(self, r) -> None:
        veri: list[str] = []
        for ham in r:
            satir = ham.decode("utf-8", "replace").rstrip("\r\n")
            if satir.startswith("data:"):
                veri.append(satir[5:].lstrip(" "))
            elif satir == "" and veri:
                metin = "\n".join(veri)
                veri = []
                try:
                    self._gonder(json.loads(metin))
                except ValueError:
                    pass
        if veri:
            try:
                self._gonder(json.loads("\n".join(veri)))
            except ValueError:
                pass

    def calis(self, giris=None) -> int:
        for satir in (giris or sys.stdin):
            satir = satir.strip()
            if not satir:
                continue
            try:
                ileti = json.loads(satir)
            except ValueError:
                continue
            t = threading.Thread(target=self._istek, args=(satir, ileti), daemon=True)
            # initialize tamamlanmadan sonraki ileti gitmesin: oturum kimliği ilk yanıttan gelir
            if isinstance(ileti, dict) and ileti.get("method") == "initialize":
                t.run()
                continue
            t.start()
            self.isler.append(t)
        for t in self.isler:
            t.join(timeout=5)
        if self.oturum:
            try:
                h = {**self.basliklar, "Mcp-Session-Id": self.oturum}
                urllib.request.urlopen(urllib.request.Request(self.url, headers=h, method="DELETE"), timeout=5).close()
            except (urllib.error.URLError, OSError):
                pass
        return 0
