"""OpenChamber'ın yerel ayar ucu (yalnız 127.0.0.1). Ağ modülü çekirdekte yasaktır (D2); bu çağrı kenardadır ve
yalnız `bellek setup` (OpenChamber kuruluysa) ya da `bellek openchamber --uygula` içinde, yazma yolunun dışında çalışır."""

from __future__ import annotations

import json
import urllib.error
import urllib.request


def put_settings(port: int, body: dict) -> str:
    """Ayarı OpenChamber'a yazdırır. "ok": yazıldı; "kapali": uygulama çalışmıyor; aksi hâlde hata özeti."""
    return put(port, "/api/config/settings", body)


def put(port: int, yol: str, body: dict) -> str:
    """OpenChamber'ın yerel bir ayar ucuna PUT (S-123: sıcak tutma ucu da). Dönüş `put_settings` ile aynı; parola
    korumalı uygulama "HTTP 401" döndürür (bellek parola istemez, oturum açmaz: çağıran ayarı bekletir)."""
    req = urllib.request.Request(f"http://127.0.0.1:{int(port)}{yol}", data=json.dumps(body).encode("utf-8"),
                                 method="PUT", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=4) as res:
            json.loads(res.read())
        return "ok"
    except urllib.error.HTTPError as e:
        e.close()
        return f"HTTP {e.code}"
    except ValueError:
        return "geçersiz yanıt"
    except OSError as e:
        # Yalnız bağlantı reddi "uygulama kapalı" demektir; zaman aşımı/sıfırlama çalışan ama yanıtsız uygulamadır
        # (çağıran dosyaya DOKUNMAZ: uygulama bellekteki ayarla üstüne yazardı).
        reason = getattr(e, "reason", e)
        if isinstance(e, ConnectionRefusedError) or isinstance(reason, ConnectionRefusedError):
            return "kapali"
        return f"yanıt yok ({type(reason).__name__})"
