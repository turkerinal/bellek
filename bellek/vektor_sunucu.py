"""Sıcak vektör sunucusu (S-79): modeli bir kez yükler, vault'un kayıtlarını gömer, unix soketinden arar.

Ayrı sanal ortamda (`bellek vektor kur`) çalışır; numpy ve fastembed yalnız burada yüklenir. Vektörler türetilmiş
veridir: `.index/vektor.db` (indeks gibi silinip yeniden kurulabilir); kayıt metni/etiketi değişince (content_hash)
yeniden gömülür. Her istekte indeksle eşitlenir: başka süreçlerin yazdığı kayıtlar da görülür.

Protokol (JSON satırı): {"op": "ping"|"search"|"stat"|"quit", ...}. Boşta `idle_s` saniye kalınca kapanır.
"""

from __future__ import annotations

import fcntl
import json
import os
import socket
import sqlite3
import sys
import time
from pathlib import Path
from typing import Callable

from . import _io
from . import frontmatter, vektor

Embed = Callable[[list[str]], "object"]  # metinler → (n, dim) float32 dizi (normalize)


def mem_mb() -> dict:
    out = {}
    try:
        with open(f"/proc/{os.getpid()}/status", encoding="utf-8") as f:
            for line in f:
                if line.startswith(("VmRSS", "VmHWM")):
                    k, v = line.split(":")
                    out[k] = round(int(v.split()[0]) / 1024, 1)
    except OSError:
        pass
    return out


class Store:
    """Vault kayıtlarının vektörleri: bellekte (id → vektör) + `.index/vektor.db` kalıcı önbellek."""

    def __init__(self, root: Path, embed_docs: Embed, embed_query: Embed, model: str):
        import numpy as np
        self.np = np
        self.root = Path(root)
        self.embed_docs, self.embed_query, self.model = embed_docs, embed_query, model
        self.ids: list[str] = []
        self.hashes: dict[str, str] = {}
        self.mat = np.zeros((0, vektor.MODEL_DIM), dtype=np.float32)
        self.db = sqlite3.connect(str(self.root / ".index" / "vektor.db"))
        self.db.execute("CREATE TABLE IF NOT EXISTS vec(id TEXT PRIMARY KEY, h TEXT NOT NULL, model TEXT NOT NULL, v BLOB NOT NULL)")
        self.db.commit()
        self.embedded_total = 0

    def close(self) -> None:
        self.db.close()

    def _doc_text(self, row) -> str:
        tags: list[str] = []
        try:
            meta, _ = frontmatter.parse((self.root / row["path"]).read_text(encoding="utf-8"))
            if isinstance(meta.get("tags"), list):
                tags = [str(t) for t in meta["tags"] if isinstance(t, (str, int, float))]
        except Exception:  # noqa: BLE001 — etiket okunamazsa yalnız metin gömülür
            pass
        return row["text"] + (" " + " ".join(tags) if tags else "")

    def sync(self) -> int:
        """İndeksteki geçerli kayıtlarla eşitler; değişen/yeni kayıtları gömer. Gömülen sayıyı döndürür."""
        np = self.np
        idx = self.root / ".index" / "index.db"
        con = sqlite3.connect(f"{idx.resolve().as_uri()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute("SELECT id, content_hash, path, text FROM notes_meta "
                               "WHERE action IS NULL AND kind != 'doc'").fetchall()
        finally:
            con.close()
        want = {r["id"]: r for r in rows}
        if set(want) == set(self.ids) and all(self.hashes.get(i) == want[i]["content_hash"] for i in self.ids):
            return 0
        cached = {r[0]: (r[1], r[2], r[3]) for r in self.db.execute("SELECT id, h, model, v FROM vec")}
        todo = [i for i, r in want.items()
                if not (i in cached and cached[i][0] == r["content_hash"] and cached[i][1] == self.model)]
        if todo:
            for s in range(0, len(todo), 32):
                part = todo[s:s + 32]
                vecs = np.asarray(self.embed_docs([self._doc_text(want[i]) for i in part]), dtype=np.float32)
                for i, v in zip(part, vecs):
                    cached[i] = (want[i]["content_hash"], self.model, v.astype(np.float32).tobytes())
                    self.db.execute("INSERT OR REPLACE INTO vec(id, h, model, v) VALUES(?,?,?,?)",
                                    (i, want[i]["content_hash"], self.model, cached[i][2]))
            self.embedded_total += len(todo)
        gone = [i for i in cached if i not in want]
        if gone:
            self.db.executemany("DELETE FROM vec WHERE id=?", [(i,) for i in gone])
        self.db.commit()
        self.ids = sorted(want)
        self.hashes = {i: want[i]["content_hash"] for i in self.ids}
        self.mat = (np.stack([np.frombuffer(cached[i][2], dtype=np.float32) for i in self.ids])
                    if self.ids else np.zeros((0, vektor.MODEL_DIM), dtype=np.float32))
        return len(todo)

    def search(self, query: str, ids: list[str], tau: float, k: int) -> list[list]:
        np = self.np
        self.sync()
        if not self.ids or not ids or k <= 0:
            return []
        pos = {i: n for n, i in enumerate(self.ids)}
        sel = [pos[i] for i in dict.fromkeys(ids) if i in pos]
        if not sel:
            return []
        q = np.asarray(self.embed_query([query]), dtype=np.float32)[0]
        sims = self.mat[sel] @ q
        order = sorted(range(len(sel)), key=lambda j: (-float(sims[j]), self.ids[sel[j]]))
        return [[self.ids[sel[j]], round(float(sims[j]), 6)] for j in order if float(sims[j]) >= tau][:k]


def _cuda_ready() -> bool:
    """GPU paketi kurulu ve CUDA sağlayıcısı yüklenebiliyor mu? pip'le gelen CUDA/cuDNN kitaplıkları önceden yüklenir."""
    try:
        import onnxruntime as ort
        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
        return "CUDAExecutionProvider" in ort.get_available_providers()
    except Exception:  # noqa: BLE001 — GPU yoksa CPU
        return False


def fastembed_model(threads: int = 4, download: bool = False, device: str = "cpu", info: dict | None = None):
    """Gerçek model (yalnız sanal ortamda). Önbellek: ~/.cache/bellek/vektor-model. İndirme yalnız `bellek vektor kur`
    yolunda (download=True); sunucu yalnız yereldeki dosyayı yükler, ağa çıkmaz.
    device="cuda" (S-83): CUDA sağlayıcısı yüklenemezse sessizce CPU'ya düşer; gerçekleşen cihaz `info["device"]`."""
    import numpy as np
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType
    try:
        TextEmbedding.add_custom_model(model=vektor.MODEL_ID, pooling=PoolingType.DISABLED, normalization=True,
                                       sources=ModelSource(hf=vektor.MODEL_REPO), dim=vektor.MODEL_DIM,
                                       model_file=vektor.MODEL_FILE, additional_files=[vektor.MODEL_FILE + "_data"],
                                       output_name="sentence_embedding")
    except ValueError:
        pass  # aynı süreçte ikinci kayıt
    kw = dict(threads=threads, cache_dir=str(vektor.model_cache_dir()), local_files_only=not download)
    emb, used = None, "cpu"
    if device == "cuda" and _cuda_ready():
        try:
            emb = TextEmbedding(vektor.MODEL_ID, providers=["CUDAExecutionProvider", "CPUExecutionProvider"], **kw)
            sess = getattr(getattr(emb, "model", None), "model", None)
            if sess is not None and "CUDAExecutionProvider" in sess.get_providers():
                used = "cuda"
        except Exception as e:  # noqa: BLE001 — sürücü/kitaplık sorunu: CPU ile devam
            print(f"bellek vektor: GPU açılamadı, CPU kullanılıyor ({type(e).__name__}: {e})", file=sys.stderr)
            emb = None
    if emb is None:
        emb = TextEmbedding(vektor.MODEL_ID, providers=["CPUExecutionProvider"], **kw)
    if device == "cuda" and used != "cuda":
        print("bellek vektor: GPU istendi ama CUDA sağlayıcısı yok; CPU kullanılıyor", file=sys.stderr)
    if info is not None:
        info["device"] = used

    def docs(texts):
        # batch_size=1 (ölçüm, 253 canlı kayıt): 32'li toplu işte kısa metinler en uzuna doldurulur → 36,5 sn ve tepe
        # RAM 825 MB; tek tek 16,7 sn ve 611 MB.
        return np.array(list(emb.embed([vektor.DOC_PREFIX + t for t in texts], batch_size=1)), dtype=np.float32)

    def query(texts):
        return np.array(list(emb.embed([vektor.QUERY_PREFIX + t for t in texts])), dtype=np.float32)
    return docs, query


# Boşta beklerken vault varlık denetimi aralığı (sn); testler kısaltır.
VAULT_CHECK_S = 60.0


def _owns(sock: Path, ino: int) -> bool:
    try:
        return os.stat(sock).st_ino == ino
    except OSError:
        return False


def _alive(path: Path) -> bool:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        s.connect(str(path))
        s.sendall(b'{"op": "ping"}\n')
        return b"ok" in s.recv(256)
    except OSError:
        return False
    finally:
        s.close()


def serve(root: Path, *, idle_s: float, embed: tuple[Embed, Embed] | None = None, sock: Path | None = None,
          model: str = vektor.MODEL_ID, threads: int = 4, out=sys.stderr, device: str = "cpu") -> int:
    root = Path(root).resolve()
    sock = sock or vektor.socket_path(root)
    sock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Geçici (deneme/test) vault: çağıran ne verirse versin kısa boşta kalma süresi (unutulan /tmp kasası olayı).
    if vektor.is_temp_vault(root):
        idle_s = min(idle_s, vektor.idle_for(root))
    try:
        # Vault başına tek sunucu: kilit model yüklemeden önce alınır. Yalnız ping'e güvenmek yetmiyordu: ilk sunucu
        # meşgulken 0,5 sn'lik ping düşünce ikinci sunucu soketi silip kuruyor, ilki erişilemez soketle 2 saat RAM
        # tutuyordu.
        lock_fd = os.open(str(sock.with_suffix(".lock")), os.O_RDWR | os.O_CREAT | _io.O_BINARY, 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(lock_fd)
            print("bellek vektor: sunucu zaten çalışıyor", file=out)
            return 0
        try:
            return _serve_locked(root, sock, idle_s=idle_s, embed=embed, model=model, threads=threads, out=out,
                                 device=device)
        finally:
            os.close(lock_fd)
    finally:
        # Başlatma kilidi her çıkış yolunda silinir (zaten çalışıyor, model yüklenemedi, boşta kapandı): yoksa
        # /tmp/bellek-<uid>/ altında her geçici vault için bayat bir .spawn dosyası birikiyordu.
        try:
            sock.with_suffix(".spawn").unlink()
        except OSError:
            pass


def _serve_locked(root: Path, sock: Path, *, idle_s: float, embed, model: str, threads: int, out, device: str) -> int:
    if sock.exists():
        if _alive(sock):  # kilitsiz eski sürüm sunucusu
            print("bellek vektor: sunucu zaten çalışıyor", file=out)
            return 0
        sock.unlink()
    t0 = time.time()
    info = {"device": "cpu" if embed is None else "test"}
    docs, query = embed or fastembed_model(threads, device=device, info=info)
    store = Store(root, docs, query, model)
    n = store.sync()
    old = os.umask(0o077)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        srv.bind(str(sock))
    finally:
        os.umask(old)
    srv.listen(16)
    my_ino = os.stat(sock).st_ino
    # Yetim sunucu önlemi: boşta beklerken en geç `tick` saniyede bir uyanıp vault hâlâ duruyor mu bakar. Silinen
    # (geçici/test) vault için sunucu idle_s (2 saat) boyunca ~700 MB RAM tutmasın.
    tick = max(0.05, min(idle_s, VAULT_CHECK_S))
    srv.settimeout(tick)
    marker = root / ".bellek-vault"
    had_marker = marker.exists()
    print(f"bellek vektor: hazır ({time.time() - t0:.1f} sn, cihaz {info['device']}, {len(store.ids)} kayıt, {n} gömüldü, "
          f"RAM {mem_mb().get('VmRSS')} MB, soket {sock})", file=out, flush=True)
    last = time.monotonic()
    try:
        while True:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                if not root.is_dir() or (had_marker and not marker.exists()):
                    print("bellek vektor: vault silinmiş, kapanıyor", file=out, flush=True)
                    return 0
                if not _owns(sock, my_ino):
                    print("bellek vektor: soket devralınmış, kapanıyor", file=out, flush=True)
                    return 0
                if time.monotonic() - last >= idle_s:
                    print(f"bellek vektor: {idle_s:.0f} sn boşta, kapanıyor", file=out, flush=True)
                    return 0
                continue
            last = time.monotonic()
            with conn:
                conn.settimeout(10)
                try:
                    buf = b""
                    while not buf.endswith(b"\n") and len(buf) < 1 << 22:
                        chunk = conn.recv(1 << 16)
                        if not chunk:
                            break
                        buf += chunk
                    req = json.loads(buf)
                    op = req.get("op")
                    if op == "ping":
                        resp = {"ok": True}
                    elif op == "search":
                        resp = {"hits": store.search(str(req["query"]), [str(i) for i in req["ids"]],
                                                     float(req["tau"]), int(req["k"]))}
                    elif op == "stat":
                        resp = {"ok": True, "pid": os.getpid(), "model": model, "count": len(store.ids),
                                "embedded_total": store.embedded_total, "mem_mb": mem_mb(), "idle_s": idle_s,
                                "device": info["device"]}
                    elif op == "quit":
                        conn.sendall(b'{"ok": true}\n')
                        return 0
                    else:
                        resp = {"error": f"bilinmeyen op: {op}"}
                except Exception as e:  # noqa: BLE001 — tek bozuk istek sunucuyu düşürmez
                    resp = {"error": f"{type(e).__name__}: {e}"}
                try:
                    conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
                except OSError:
                    pass
    finally:
        srv.close()
        store.close()
        if _owns(sock, my_ino):  # devralındıysa yeni sahibin soketi silinmez
            try:
                sock.unlink()
            except OSError:
                pass
