import io, json, unittest
import test_margen_base as b
import nint_reparto as n, nint_prestamo as pr, nint_nodo as N
from test_margen_base import LIV,KAY,MIG,MAC,F,G
class R:
    def __init__(s, cuerpo): s.b = cuerpo
    def __enter__(s): return s
    def __exit__(s, *a): pass
    def read(s): return s.b
class A(b.T):
    def setUp(s):
        super().setUp(); N.crear_clave(s.d / "red.pem"); s.llave_red = N.publica(N.cargar_clave(s.d / "red.pem")); s.subidas = []; s.cae = False
        def abrir(req, timeout=30):
            if s.cae: raise OSError("buzón caído")
            s.subidas.append(json.loads(req.data)); return R(b'{"guardados": 1}')
        s.c["pago_partido"] = {"red": "nint-1", "firmante": str(s.d / "red.pem"), "buzon": "https://x", "pendiente": str(s.d / "asig.json"), "_abrir": abrir}
    def test_firma_lo_que_publica(s):
        s.pasa(); o = s.o(); a = s.subidas[-1]
        s.assertTrue(pr.asignacion_valida(a, "nint-1", s.llave_red))
        s.assertEqual(set(a["memorias"]), set(s.q4()) - {LIV}); s.assertEqual(a["coordinador"], LIV)
        s.assertFalse(set(a["memorias"]) & s.at())                                   # el atacante no cobra del modelo partido
        s.assertFalse((s.d / "asig.json").exists())
    def test_buzon_caido_no_rompe_y_reintenta(s):
        s.cae = True; r = s.pasa(); s.assertIn(r["accion"], ("publicar", "renovar")); s.assertTrue((s.d / "p.json").exists())
        s.assertTrue((s.d / "asig.json").exists()); s.assertEqual(s.subidas, [])
        s.cae = False; s.pasa(); s.assertEqual(len(s.subidas), 1); s.assertFalse((s.d / "asig.json").exists())
    def test_sin_pago_partido_nada(s):
        s.c.pop("pago_partido"); s.pasa(); s.assertEqual(s.subidas, []); s.assertFalse((s.d / "asig.json").exists())
    def test_llave_rota_no_rompe(s):
        (s.d / "red.pem").write_text("x"); r = s.pasa(); s.assertTrue((s.d / "p.json").exists()); s.assertEqual(s.subidas, [])
for k in [k for k in dir(b.T) if k.startswith("test_") and k not in A.__dict__]: setattr(A, k, None)
if __name__ == "__main__": unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(A))
