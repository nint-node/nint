"""Ollama propio del nodo Linux (nint_ollama_propio): versión fijada, paquete comprobado, sin CUDA si no hay
tarjeta, modelos del sistema enlazados sin copiar, arranque en su puerto y vuelta al del sistema si algo falla."""
import hashlib, io, json, os, socket, sys, tarfile, tempfile, time, unittest
from pathlib import Path
from unittest import mock

import nint_ollama_propio as op


def puerto_libre():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


FALSO_OLLAMA = """#!{py}
import http.server, json, os
v = os.environ.get("FALSO_VERSION", "0.40.21")
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        b = json.dumps({{"version": v}}).encode(); self.send_response(200); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
h, p = os.environ["OLLAMA_HOST"].split(":")
http.server.HTTPServer((h, int(p)), H).serve_forever()
"""


class TestOllamaPropio(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def test_deseado_y_cambio_desde_modelos_json(self):
        with mock.patch.object(op, "arquitectura", return_value="amd64"):
            self.assertEqual(op.deseado(None), (op.VERSION, "amd64", op.PAQUETES["amd64"]))
            self.assertEqual(op.deseado({"ollama_linux": {"version": "0.41.0", "amd64": {"sha256": "a" * 64}}}),
                             ("0.41.0", "amd64", "a" * 64))
            self.assertIsNone(op.deseado({"ollama_linux": {"version": "0.41.0", "arm64": {"sha256": "a" * 64}}}))
        with mock.patch.object(op, "arquitectura", return_value="arm64"):
            self.assertIsNone(op.deseado(None))   # sin paquete fijado para esa arquitectura: no se hace nada

    def test_solo_linux_de_la_linea(self):
        with mock.patch.object(sys, "platform", "linux"):
            self.assertTrue(op.aplica({}))
            self.assertFalse(op.aplica({"sin_descargar_motores": True}))
            self.assertFalse(op.aplica({"motor_local": "llamacpp"}))
            self.assertFalse(op.aplica({"ollama_propio": False}))
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertFalse(op.aplica({}))

    def test_sin_cuda_si_no_hay_tarjeta(self):
        self.assertTrue(op._quiere("bin/ollama", False))
        self.assertTrue(op._quiere("./lib/ollama/libggml-cpu-haswell.so", False))
        self.assertFalse(op._quiere("lib/ollama/cuda_v12/libcublas.so", False))
        self.assertTrue(op._quiere("lib/ollama/cuda_v12/libcublas.so", True))
        self.assertFalse(op._quiere("etc/passwd", True))

    def test_enlaza_modelos_sin_copiar(self):
        sis = self.d / "sistema"
        (sis / "blobs").mkdir(parents=True)
        (sis / "manifests" / "registry.ollama.ai" / "library" / "qwen3").mkdir(parents=True)
        (sis / "blobs" / ("sha256-" + "1" * 64)).write_bytes(b"pesos" * 1000)
        (sis / "manifests" / "registry.ollama.ai" / "library" / "qwen3" / "4b").write_text("{}")
        propios = self.d / "propios"
        self.assertEqual(op.enlazar_modelos(propios, [sis]), 1)
        b = propios / "blobs" / ("sha256-" + "1" * 64)
        self.assertEqual(b.read_bytes(), b"pesos" * 1000)
        self.assertTrue(b.is_symlink() or os.stat(b).st_ino == os.stat(sis / "blobs" / b.name).st_ino)   # no es copia
        self.assertTrue((propios / "manifests" / "registry.ollama.ai" / "library" / "qwen3" / "4b").is_file())
        self.assertEqual(op.enlazar_modelos(propios, [sis]), 0)   # una sola vez

    def paquete(self, extra=b""):
        try:
            import zstandard
        except ImportError:
            self.skipTest("sin zstandard")
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for nombre, datos in (("bin/ollama", FALSO_OLLAMA.format(py=sys.executable).encode()),
                                  ("lib/ollama/libggml-base.so", b"x"), ("lib/ollama/cuda_v12/libcublas.so", b"y" * 100)):
                ti = tarfile.TarInfo(nombre); ti.size = len(datos); ti.mode = 0o755
                tf.addfile(ti, io.BytesIO(datos))
        z = zstandard.ZstdCompressor().compress(buf.getvalue() + extra)
        f = self.d / "paquete.tar.zst"
        f.write_bytes(z)
        return f, hashlib.sha256(z).hexdigest()

    def test_paquete_con_sha_distinto_no_se_usa(self):
        f, sha = self.paquete()
        op.carpeta(self.d).mkdir(parents=True)
        with self.assertRaises(RuntimeError):
            op.bajar_y_extraer(self.d, "0.40.21", "amd64", "0" * 64, url=f.as_uri())
        self.assertFalse((op.carpeta(self.d) / "0.40.21").exists())

    def test_extrae_arranca_y_cambia_de_version(self):
        f, sha = self.paquete()
        op.carpeta(self.d).mkdir(parents=True)
        with mock.patch.object(op, "_con_cuda", return_value=False):
            raiz = op.bajar_y_extraer(self.d, "0.40.21", "amd64", sha, url=f.as_uri())
        self.assertTrue((raiz / "bin" / "ollama").is_file())
        self.assertFalse((raiz / "lib" / "ollama" / "cuda_v12").exists())
        puerto = puerto_libre()
        mj = {"ollama_linux": {"version": "0.40.21", "amd64": {"sha256": sha}}}
        with mock.patch.object(op, "arquitectura", return_value="amd64"), mock.patch.object(op, "dirs_sistema", return_value=[]):
            try:
                url = op.listo(self.d, mj, puerto)
                self.assertEqual(url, f"http://127.0.0.1:{puerto}")
                self.assertEqual(op.version_en(url), "0.40.21")
                # otra versión pedida y aún sin preparar: no se usa (sigue el del sistema)
                self.assertIsNone(op.listo(self.d, {"ollama_linux": {"version": "0.41.0", "amd64": {"sha256": sha}}}, puerto))
            finally:
                op.parar(self.d)
            time.sleep(0.5)
            self.assertIsNone(op.version_en(f"http://127.0.0.1:{puerto}"))

    def test_aviso_si_no_puede_leer_los_del_sistema(self):
        c = op.carpeta(self.d); c.mkdir(parents=True)
        (c / "estado.json").write_text(json.dumps({"version": "0.40.21", "enlazados": 0, "sin_acceso": ["/usr/share/ollama/.ollama/models"]}))
        self.assertIn("no puedo leer", op.aviso_modelos(self.d))
        (c / "modelos" / "blobs").mkdir(parents=True)
        (c / "modelos" / "blobs" / ("sha256-" + "1" * 64)).write_bytes(b"x")
        self.assertIsNone(op.aviso_modelos(self.d))

    def test_poco_disco_no_empieza(self):
        op.carpeta(self.d).mkdir(parents=True)
        with mock.patch.object(op.shutil, "disk_usage", return_value=mock.Mock(free=1e9)), mock.patch.object(op, "_con_cuda", return_value=False):
            with self.assertRaises(RuntimeError):
                op.bajar_y_extraer(self.d, "0.40.21", "amd64", "0" * 64, url="file:///no-existe")

    def test_fallo_espera_antes_de_reintentar(self):
        c = op.carpeta(self.d); c.mkdir(parents=True)
        (c / "fallo.json").write_text(json.dumps({"hora": time.time(), "error": "x"}))
        self.assertFalse(op.preparar_en_segundo_plano(self.d))


class TestNodoUsaPropio(unittest.TestCase):
    def test_cambia_de_ollama_y_descarga_el_del_sistema(self):
        import nint_nodo as nn
        n = object.__new__(nn.Nodo)
        n.cfg, n.dir, n.nombre = {}, Path(tempfile.mkdtemp()), "yo"
        llamadas = []

        class Sistema:
            def llamar(self, ruta, datos=None, timeout=0):
                llamadas.append((ruta, datos))
                return {"models": [{"name": "qwen3:4b-instruct-2507-q4_K_M"}]} if ruta == "/api/ps" else {}
        n.ollama = Sistema()
        resumen = {}
        with mock.patch.object(op, "aplica", return_value=True), mock.patch.object(op, "listo", return_value="http://127.0.0.1:11435"):
            n.usar_ollama_propio(resumen)
        self.assertEqual(n.ollama.url, "http://127.0.0.1:11435")
        self.assertEqual(resumen["ollama_propio"], "http://127.0.0.1:11435")
        self.assertIn(("/api/generate", {"model": "qwen3:4b-instruct-2507-q4_K_M", "keep_alive": 0}), llamadas)

    def test_sin_propio_sigue_el_del_sistema(self):
        import nint_nodo as nn
        n = object.__new__(nn.Nodo)
        n.cfg, n.dir, n.nombre = {}, Path(tempfile.mkdtemp()), "yo"
        n.ollama = sistema = object()
        with mock.patch.object(op, "aplica", return_value=True), mock.patch.object(op, "listo", return_value=None), \
                mock.patch.object(op, "preparar_en_segundo_plano", return_value=True):
            n.usar_ollama_propio({})
        self.assertIs(n.ollama, sistema)
        self.assertIn("preparando", (n.dir / "registro.jsonl").read_text())


if __name__ == "__main__":
    unittest.main()
