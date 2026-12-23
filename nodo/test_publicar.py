"""Publicar código sin un solo equipo: el servidor prepara desde GitHub, firman 2 de 3 desde su app, se publica.
GitHub y el buzón son de mentira (en memoria); la criptografía y los ficheros son los de verdad."""
import hashlib, json, tempfile, unittest
from pathlib import Path

import nint_codigo_firmado as F
import nint_cofirma as C
import nint_publicar as P

A, B = "a" * 40, "b" * 40
URL = "https://buzon.test"


class Mundo:
    """GitHub (commits A y B en main, C fuera de main) + un buzón que usa nint_publicar de verdad."""

    def __init__(self, d: Path):
        self.conf = {"archivos": str(d / "archivos"), "codigo": str(d / "codigo"), "exigir_historica": True}
        Path(self.conf["archivos"]).mkdir(parents=True)
        man = {"formato": "nint-distribucion-1", "archivos": {"nint_nodo.py": "nodo/nint_nodo.py",
               "modelos.json": "nodo/modelos.json"}, "datos_servidor": ["red.json"]}
        self.repo = {}
        for c, texto in ((A, "print('v1')\n"), (B, "print('v2')\n"), ("c" * 40, "print('malo')\n")):
            self.repo[c] = {"nodo/DISTRIBUCION.json": json.dumps(man).encode(), "nodo/nint_nodo.py": texto.encode(),
                            "nodo/modelos.json": b'{"modelos": []}\n'}
        (Path(self.conf["archivos"]) / "red.json").write_text('{"committee": ["x"], "threshold": 1}\n')
        self.main = [A, B]
        self.manipular = None

    def pedir(self, url, datos=None, timeout=60):
        if url.startswith("https://raw.githubusercontent.com/"):
            _, commit, ruta = url.split("/", 5)[4], url.split("/")[5], "/".join(url.split("/")[6:])
            return self.repo[commit][ruta]
        if url.startswith("https://api.github.com/repos/nint-node/nint/commits/main"):
            return json.dumps({"sha": self.main[-1]}).encode()
        if url.startswith("https://api.github.com/repos/nint-node/nint/compare/"):
            base, cabeza = url.rsplit("/", 1)[1].split("...")
            if cabeza == "main":
                return json.dumps({"status": "ahead" if base in self.main[:-1] else
                                   "identical" if base == self.main[-1] else "diverged"}).encode()
            return json.dumps({"commits": [{"commit": {"message": f"cambio hacia {cabeza[:4]}\n\ndetalle"}}]}).encode()
        if url == URL + "/v1/codigo/pendiente":
            out = P.pendiente(self.conf)
            if self.manipular and "pendiente" in out:
                self.manipular(out["pendiente"])
            return json.dumps(out).encode()
        if url == URL + "/v1/codigo/firma":
            code, out = P.recibir_firma(self.conf, json.loads(datos))
            if code != 200:
                import io, urllib.error
                raise urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(json.dumps(out).encode()))
            return json.dumps(out).encode()
        if url.startswith(URL + "/archivos/"):
            return (Path(self.conf["archivos"]) / url.rsplit("/", 1)[1]).read_bytes()
        raise AssertionError(url)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); d = Path(self.tmp.name)
        self.m = Mundo(d)
        self.dir = {n: d / n for n in ("sebastian", "miguel", "liv", "otro")}
        self.pub = {n: C.mi_llave(self.dir[n]) for n in self.dir}
        self.antes = F.LLAVES_PUBLICAS, F.UMBRAL, F.LLAVE_HISTORICA
        F.LLAVE_HISTORICA = self.pub["sebastian"]
        F.LLAVES_PUBLICAS = (self.pub["sebastian"], self.pub["miguel"], self.pub["liv"])
        F.UMBRAL = 2
        a = Path(self.m.conf["archivos"])          # lo que se sirve hoy: versión vieja firmada solo por Sebastian
        (a / "nint_nodo.py").write_text("print('v0')\n")
        (a / "SHA256SUMS").write_bytes(P.hacer_sumas({n: (a / n).read_bytes() for n in ("nint_nodo.py", "red.json")}))
        F.firmar(a / "SHA256SUMS", self.dir["sebastian"] / C.NOMBRE_LLAVE, serie=1000)

    def tearDown(self):
        F.LLAVES_PUBLICAS, F.UMBRAL, F.LLAVE_HISTORICA = self.antes
        self.tmp.cleanup()

    def firmar(self, quien, **kw):
        return C.firmar(URL, self.dir[quien], pedir=self.m.pedir, **kw)

    def publicado(self):
        a = Path(self.m.conf["archivos"])
        return a / "SHA256SUMS", a / "SHA256SUMS.firma"



class Publicar(Base):
    def test_dos_de_tres_con_la_historica_mientras_haga_falta(self):
        self.assertEqual(P.preparar(self.m.conf, pedir=self.m.pedir)["estado"], "pendiente")
        self.assertEqual(P.preparar(self.m.conf, pedir=self.m.pedir)["estado"], "ya pendiente")
        r = C.revisar(URL, self.dir["miguel"], pedir=self.m.pedir)
        self.assertTrue(r["coincide"], r); self.assertTrue(r["soy_firmante"]); self.assertEqual(r["commit"], B)
        self.assertEqual(self.firmar("miguel")["faltan"], 1)
        out = self.firmar("liv")
        self.assertEqual((out["estado"], out.get("falta_historica")), ("guardada", True))   # 2 de 3, sin la histórica
        self.assertEqual((Path(self.m.conf["archivos"]) / "nint_nodo.py").read_text(), "print('v0')\n")   # aún no
        self.assertEqual(self.firmar("sebastian")["estado"], "publicada")
        s, f = (x.read_bytes() for x in self.publicado())
        self.assertEqual(F.comprobar(s, f), json.loads(f)["serie"])                    # verificador nuevo (2 de 3)
        viejo = {k: json.loads(f)[k] for k in ("formato", "serie", "sumas_sha256", "firma")}
        F.comprobar(s, json.dumps(viejo).encode(), [self.pub["sebastian"]], 1)          # apps con el verificador viejo
        self.assertEqual((Path(self.m.conf["archivos"]) / "nint_nodo.py").read_text(), "print('v2')\n")
        self.assertEqual(json.loads((Path(self.m.conf["codigo"]) / "publicado.json").read_text())["commit"], B)
        self.assertEqual(P.preparar(self.m.conf, pedir=self.m.pedir)["estado"], "ya publicada")

    def test_sebastian_solo_publica(self):
        P.preparar(self.m.conf, pedir=self.m.pedir)
        self.assertEqual(self.firmar("sebastian")["estado"], "publicada")
        s, f = (x.read_bytes() for x in self.publicado())
        self.assertGreater(F.comprobar(s, f), 0)

    def test_una_sola_de_las_otras_no_basta(self):
        self.m.conf["exigir_historica"] = False
        P.preparar(self.m.conf, pedir=self.m.pedir)
        self.assertEqual(self.firmar("liv")["faltan"], 1)
        self.assertEqual((Path(self.m.conf["archivos"]) / "nint_nodo.py").read_text(), "print('v0')\n")

    def test_sin_el_mac_de_sebastian(self):
        self.m.conf["exigir_historica"] = False
        P.preparar(self.m.conf, A, pedir=self.m.pedir)
        self.firmar("miguel")
        self.assertEqual(self.firmar("liv")["estado"], "publicada")
        P.preparar(self.m.conf, pedir=self.m.pedir)                 # siguiente versión (B)
        r = C.revisar(URL, self.dir["liv"], pedir=self.m.pedir)
        self.assertEqual(r["novedades"], ["cambio hacia bbbb"])
        self.assertEqual(self.firmar("liv")["faltan"], 1)
        self.assertEqual(self.firmar("liv")["faltan"], 1)          # la misma persona dos veces no cuenta doble
        self.assertEqual(self.firmar("miguel")["estado"], "publicada")
        s, f = (x.read_bytes() for x in self.publicado())
        self.assertGreater(F.comprobar(s, f), 0)

    def test_servidor_tomado_no_consigue_firmas(self):
        P.preparar(self.m.conf, pedir=self.m.pedir)
        pend = Path(self.m.conf["codigo"]) / "pendiente"
        malo = b"print('malo')\n"
        (pend / "ficheros" / "nint_nodo.py").write_bytes(malo)
        lista = (pend / "SHA256SUMS").read_text().replace(hashlib.sha256(b"print('v2')\n").hexdigest(),
                                                          hashlib.sha256(malo).hexdigest())
        def cambiar(p):           # el servidor enseña una lista con su fichero y la firma «a juego»
            p["sumas"] = lista
            p["sumas_sha256"] = p["firma"]["sumas_sha256"] = hashlib.sha256(lista.encode()).hexdigest()
        self.m.manipular = cambiar
        out = self.firmar("miguel")
        self.assertEqual(out["error"], "no_coincide"); self.assertIn("nint_nodo.py", out["fallos"][0])

    def test_commit_fuera_de_main(self):
        P.preparar(self.m.conf, "c" * 40, pedir=self.m.pedir)
        out = self.firmar("miguel")
        self.assertEqual(out["error"], "no_coincide"); self.assertIn("main", out["fallos"][0])

    def test_datos_de_la_red_se_ensenan_y_se_aceptan_aparte(self):
        self.m.conf["exigir_historica"] = False
        P.preparar(self.m.conf, A, pedir=self.m.pedir)
        self.firmar("miguel"); self.firmar("liv")                   # primera versión publicada
        datos = Path(self.m.conf["codigo"]) / "datos"; datos.mkdir()
        (datos / "red.json").write_text('{"committee": ["x", "y"], "threshold": 2}\n')
        P.preparar(self.m.conf, A, pedir=self.m.pedir)              # mismo commit, otros datos: nueva pendiente
        r = C.revisar(URL, self.dir["miguel"], pedir=self.m.pedir)
        self.assertTrue(r["coincide"], r)
        self.assertEqual(r["cambios_datos"], [{"fichero": "red.json", "claves": ["committee", "threshold"]}])
        self.assertEqual(self.firmar("miguel")["error"], "datos_sin_aceptar")
        self.firmar("miguel", aceptar_datos=True)
        self.assertEqual(self.firmar("liv", aceptar_datos=True)["estado"], "publicada")
        self.assertIn('"threshold": 2', (Path(self.m.conf["archivos"]) / "red.json").read_text())

    def test_quien_no_es_firmante(self):
        P.preparar(self.m.conf, pedir=self.m.pedir)
        self.assertEqual(self.firmar("otro")["error"], "no_firmante")
        pend = json.loads(self.m.pedir(URL + "/v1/codigo/pendiente"))["pendiente"]
        code, _ = P.recibir_firma(self.m.conf, {"llave": self.pub["otro"], "firma": "AA==", "serie": pend["serie"],
                                                "sumas_sha256": pend["sumas_sha256"]})
        self.assertEqual(code, 403)
        code, _ = P.recibir_firma(self.m.conf, {"llave": self.pub["miguel"], "firma": "AA==", "serie": pend["serie"],
                                                "sumas_sha256": pend["sumas_sha256"]})
        self.assertEqual(code, 400)

    def test_manifiesto_raro(self):
        for m in ({"formato": "x", "archivos": {"a": "b"}}, {"formato": "nint-distribucion-1", "archivos": {"../x": "a"}},
                  {"formato": "nint-distribucion-1", "archivos": {"a.py": "../../etc/passwd"}},
                  {"formato": "nint-distribucion-1", "archivos": {"SHA256SUMS": "nodo/x"}}):
            with self.assertRaises(ValueError):
                P.leer_manifiesto(json.dumps(m).encode())

    def test_manifiesto_del_repo(self):
        raiz = Path(__file__).resolve().parent.parent
        datos = (raiz / P.MANIFIESTO).read_bytes()
        man = P.leer_manifiesto(datos)
        self.assertTrue(all((raiz / r).is_file() for r in man.values()), [r for r in man.values() if not (raiz / r).is_file()])
        self.assertEqual(P.datos_servidor(datos), ["nodos-inicio.json", "red.json"])
        self.assertIn("nint_codigo_firmado.py", man)


class Llave(unittest.TestCase):
    def test_sale_de_la_llave_del_nodo_y_se_rehace_igual(self):
        with tempfile.TemporaryDirectory() as t:
            a, b = Path(t) / "a", Path(t) / "b"
            a.mkdir(); b.mkdir()
            F.crear_llave(a / "clave.pem")
            (b / "clave.pem").write_bytes((a / "clave.pem").read_bytes())      # copia del nodo en otro equipo
            ka, kb = C.mi_llave(a), C.mi_llave(b)
            self.assertEqual(ka, kb)
            self.assertNotEqual(ka, F.llave_publica(a / "clave.pem"))
            self.assertEqual(C.mi_llave(a), ka)                                 # ya existe: la misma


class Buzon(Base):
    """Las dos rutas nuevas del buzón de verdad (HTTP en local)."""

    def test_rutas_del_buzon(self):
        import threading, urllib.request
        from http.server import ThreadingHTTPServer
        import nint_buzon as Bz
        d = Path(self.tmp.name)
        (d / "red2.json").write_text(json.dumps({"network": "t", "chain_id": "nint-t", "nodes": {}}))
        (d / "nodos.json").write_text("{}"); (d / "modelos.json").write_text('{"modelos": []}')
        b = Bz.Buzon(dict(self.m.conf, red=str(d / "red2.json"), nodos=str(d / "nodos.json"),
                          modelos=str(d / "modelos.json"), datos=str(d / "datos")))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Bz.manejador(b))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_port}"
        try:
            P.preparar(self.m.conf, pedir=self.m.pedir)
            real = self.m.pedir
            def pedir(url, datos=None, timeout=60):
                if url.startswith(URL):
                    return urllib.request.urlopen(urllib.request.Request(base + url[len(URL):], datos,
                                                  {"Content-Type": "application/json"}), timeout=10).read()
                return real(url, datos, timeout)
            self.assertEqual(C.firmar(URL, self.dir["miguel"], pedir=pedir)["faltan"], 1)
            C.firmar(URL, self.dir["liv"], pedir=pedir)
            self.assertEqual(C.firmar(URL, self.dir["sebastian"], pedir=pedir)["estado"], "publicada")
            # lo publicado se sirve aunque no esté en DISTRIBUIDOS, y lo demás no
            self.assertEqual(urllib.request.urlopen(base + "/archivos/nint_nodo.py").read(), b"print('v2')\n")
            with self.assertRaises(Exception):
                urllib.request.urlopen(base + "/archivos/publicado.json")
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
