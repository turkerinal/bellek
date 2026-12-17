"""Kenar bileşenleri: ağ kullanan, isteğe bağlı, varsayılan KAPALI parçalar.

- `serve.py`: yalnız 127.0.0.1'de dinleyen, token korumalı ingest/recall sunucusu.

Çekirdek (`bellek/*.py`) ve kancalar (`bellek/hosts/`) bu paketi import ETMEZ; yazma yolu
ağdan bağımsız kalır (D2). Sunucu yazmak için aynı `vault.write()`'ı çağırır.
"""
