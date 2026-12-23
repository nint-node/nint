"""El ciclo del nodo solo firma papel mientras presta, y nunca se rompe (python3 -m unittest test_papel_ciclo)."""
import json, tempfile, unittest
from pathlib import Path
import nint_presta as P


class Ciclo(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); d = Path(self.t.name)
        (d / "datos" / "presta").mkdir(parents=True); self.cfg = d / "nodo.json"; self.cfg.write_text('{"dir": "datos"}')
        self.e = d / "datos" / "presta" / "estado.json"
        from nint_nodo import crear_clave
        self.pub = crear_clave(d / "datos" / "clave.pem")

    def tearDown(self):
        self.t.cleanup()

    def test_prestando(self):
        self.assertFalse(P.prestando(self.cfg))
        self.e.write_text("roto"); self.assertFalse(P.prestando(self.cfg))
        self.e.write_text(json.dumps({"prestando": False})); self.assertFalse(P.prestando(self.cfg))
        self.e.write_text(json.dumps({"prestando": True, "papel": "coordinador"})); self.assertTrue(P.prestando(self.cfg))

    def test_datos_papel_raros(self):
        for o in (None, {}, {"activo": False}, {"prestamistas": []}, {"prestamistas": {"b": {"puerto": "x"}}},
                  {"prestamistas": {"b": {"puerto": 50101, "hasta": 9e9}, "a": {"papel": "coordinador", "trozos": "x"}}}):
            self.assertIsNone(P.datos_papel(o, "b"))

    def test_buzon_viejo_no_rompe(self):
        o = {"v": 1, "prestamistas": {self.pub: {"puerto": 50101, "hasta": 9e9}, "c" * 64: {
            "papel": "coordinador", "hasta": 9e9, "trozos": [{"puerto": 50101, "memoria_gb": 3}], "memoria_local_gb": 20,
            "modelo": {"nombre": "q", "partes": [{"gguf_url": "https://huggingface.co/x/a.gguf", "sha256": "ab" * 32, "tamaño": 1}]}}}}
        self.assertEqual(P.datos_papel(o, self.pub)["memoria_gb"], 3)
        def roto(req): raise OSError("404")
        self.assertEqual(P.firmar_papel(self.cfg, o, "http://x", roto), "reintentar")      # buzón caído o viejo
        def viejo(req):                                                                    # buzón que no paga
            import io; return io.BytesIO(b'{"network": "nint-1"}')
        self.assertEqual(P.firmar_papel(self.cfg, o, "http://x", viejo), "no_paga")
        self.assertFalse((self.cfg.parent / "datos/presta/papel.json").exists())


if __name__ == "__main__":
    unittest.main()
