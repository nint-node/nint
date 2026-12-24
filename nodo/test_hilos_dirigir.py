"""python test_hilos_dirigir.py: quien dirige el modelo partido usa la mitad de los procesadores (calienta menos)."""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent)); import nint_presta as P


class Hilos(unittest.TestCase):
    def test_mitad_y_dos_como_poco(s):
        s.assertEqual(P.hilos_dirigir(8), ["-t", "4", "-tb", "4"])
        s.assertEqual(P.hilos_dirigir(16), ["-t", "8", "-tb", "8"])
        s.assertEqual(P.hilos_dirigir(2), ["-t", "2", "-tb", "2"])
        s.assertEqual(P.hilos_dirigir(1), ["-t", "2", "-tb", "2"])

    def test_va_en_las_dos_ordenes_de_llama_server(s):
        t = (Path(__file__).resolve().parent / "nint_presta.py").read_text(encoding="utf-8")
        s.assertEqual(t.count("*SIN_GUARDAR, *hilos_dirigir()"), 2)


class Prioridad(unittest.TestCase):
    def test_presta_y_dirige_con_prioridad_baja(s):
        t = (Path(__file__).resolve().parent / "nint_presta.py").read_text(encoding="utf-8")
        for f in ("def servir(", "def coordinar("):
            cuerpo = t[t.index(f):t.index("\ndef ", t.index(f) + 1)]
            s.assertIn("os.nice(10)", cuerpo, f)


if __name__ == "__main__":
    unittest.main()
