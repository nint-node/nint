"""Primera sincronización con una conexión que se corta (caso de Luis, 14 dic): no debe fallar entera,
debe guardar lo ya bajado, no bajar historial viejo y terminar en ciclos siguientes."""
import datetime as dt
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from nint_nodo import firmar, publica  # noqa: E402


def _pem(k):
    return k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def test_sincronizar_con_cortes(tmp_path):
    yo, otro = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    pub_yo, pub_otro = publica(yo), publica(otro)
    hoy = dt.datetime.now(dt.timezone.utc).date()
    viejo = (hoy - dt.timedelta(days=10)).isoformat() + ".jsonl"
    nuevo = hoy.isoformat() + ".jsonl"
    linea = lambda i: json.dumps(firmar(otro, {"tipo": "respuesta", "clave_publica": pub_otro, "i": i}))  # noqa: E731
    ficheros = {viejo: ("\n".join(linea(i) for i in range(50)) + "\n").encode(),
                nuevo: ("\n".join(linea(i) for i in range(5)) + "\n").encode()}
    pedidos, cortar = [], {"n": 2}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _ok(self, cuerpo: bytes):
            self.send_response(200); self.send_header("Content-Length", str(len(cuerpo))); self.end_headers()
            self.wfile.write(cuerpo)

        def do_GET(self):
            p = self.path.split("?")[0]
            pedidos.append(p)
            if p == "/v1/red":
                return self._ok(json.dumps({"nodos": {pub_otro: "otro"}}).encode())
            if p.startswith("/v1/traslado/"):
                return self._ok(b'{"equipo": null}')
            if p == "/v1/registros/otro/":
                return self._ok(json.dumps({f: len(b) for f, b in ficheros.items()}).encode())
            if p.startswith("/v1/registros/otro/"):
                if cortar["n"] > 0:                     # la conexión se corta a mitad
                    cortar["n"] -= 1
                    self.connection.close(); return
                return self._ok(ficheros[p.rsplit("/", 1)[1]])
            self.send_response(404); self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    (tmp_path / "datos").mkdir()
    (tmp_path / "datos" / "clave.pem").write_bytes(_pem(yo))
    conf = tmp_path / "nodo.json"
    conf.write_text(json.dumps({"nodo": pub_yo[:16], "dir": "datos"}))
    try:
        r = subprocess.run([sys.executable, str(HERE / "nint_enlace.py"), "--config", str(conf), "--url", url,
                            "--solo-bajar", "sincronizar"], capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr[-2000:]
        est = json.loads((tmp_path / "datos" / "enlace.json").read_text())
        assert est["traido"][f"otro/{viejo}"] == len(ficheros[viejo])      # historial viejo: no se baja
        assert f"/v1/registros/otro/{viejo}" not in pedidos
        assert est["traido"][f"otro/{nuevo}"] == len(ficheros[nuevo])      # lo reciente llegó tras reintentar
        assert len((tmp_path / "datos" / "ajenos" / "otro" / nuevo).read_text().splitlines()) == 5
    finally:
        srv.shutdown()
