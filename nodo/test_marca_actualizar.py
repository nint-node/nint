"""python test_marca_actualizar.py: la marca «actualizando» de la app de Windows (0.1.17) llega a la ficha firmada."""
import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nint_enlace as E


class T(unittest.TestCase):
    def setUp(s):
        s.d = Path(tempfile.mkdtemp()); s.m = s.d / "actualizando"; s.mandadas = []
        for n in ("pedir", "ficha", "equipo", "firmar"):
            s.addCleanup(setattr, E, n, getattr(E, n))
        E.pedir = lambda url, datos=None, **k: s.mandadas.append(json.loads(datos)) or b"{}"
        E.ficha = lambda cfg, d: {"ram_gb": 16.0, "disco_libre_gb": 100.0, "clase": "windows-amd64-cpu", "presta": {"rpc": True, "llama": False}}
        E.equipo = lambda d: ""
        E.firmar = lambda clave, x: dict(x, firma="f")

    def manda(s):
        return E.mandar_ficha({}, s.d, "http://x", None, "a" * 64, marca=s.m)

    def test_sin_marca_como_siempre(s):
        s.assertTrue(s.manda()); s.assertFalse(s.manda())
        s.assertEqual(set(s.mandadas[0]), {"tipo", "clave_publica", "equipo", "descarga", "hora", "firma"})

    def test_con_marca_enseguida_y_con_los_dos_campos(s):
        s.assertTrue(s.manda())
        s.m.write_text(json.dumps({"actualizar_pendiente": True, "desde": 1797420000}))
        s.assertTrue(s.manda()); s.assertEqual((s.mandadas[-1]["actualizar_pendiente"], s.mandadas[-1]["desde"]), (True, 1797420000))
        s.assertFalse(s.manda())                                     # la misma marca, como mucho cada 5 minutos
        s.m.unlink(); s.assertTrue(s.manda()); s.assertNotIn("actualizar_pendiente", s.mandadas[-1])   # al quitarla, enseguida

    def test_marcas_raras_no_cuentan(s):
        for x in ("", "[]", '{"actualizar_pendiente": "si", "desde": 1}', '{"actualizar_pendiente": true, "desde": true}', '{"actualizar_pendiente": true}'):
            s.m.write_text(x); s.assertEqual(E.marca_actualizar(s.m), {}, x)


if __name__ == "__main__":
    unittest.main()
