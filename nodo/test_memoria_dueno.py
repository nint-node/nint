"""Laptops básicas (17 dic): en un equipo de menos de 12 GB, NINT mira la memoria que de verdad le queda al
dueño y siempre le deja un margen. Si no cabe, el modelo se salta; si se acaba, se suelta y espera 30 min."""
import json, tempfile, time, unittest
from pathlib import Path

import nint_nodo as nn
import nint_presta as np_
import nint_entrena as ne


class Equipo:
    """Simula un equipo: justo o no, y cuánta memoria libre le queda."""
    def __init__(self, justo=True, libre=6.0):
        self.justo, self.libre = justo, libre

    def __enter__(self):
        self.orig = nn.equipo_justo, nn.libre_real_gb
        nn.equipo_justo = lambda total=None: self.justo
        nn.libre_real_gb = lambda: self.libre
        return self

    def __exit__(self, *a):
        nn.equipo_justo, nn.libre_real_gb = self.orig


def nodo(d: Path):
    n = object.__new__(nn.Nodo)
    n.nombre, n.dir, n.estado, n.estado_path = "yo", d, {}, d / "estado.json"
    modelos = json.loads((Path(__file__).parent / "modelos.json").read_text())["modelos"]
    n.cfg = {"modelos": modelos}
    n.motor_local = False
    huellas = {m["nombre"]: {k: m[k] for k in ("pesos_sha256", "plantilla_sha256", "sistema_sha256")} for m in modelos}

    class O:
        def huella(self, nombre):
            return huellas[nombre]
    n.ollama = O()
    return n


class TestModelos(unittest.TestCase):
    def test_memoria_de_cada_modelo(self):
        por = {m["nombre"]: nn.memoria_modelo_gb(m) for m in json.loads(Path("modelos.json").read_text())["modelos"]}
        self.assertTrue(1.0 < por["qwen2.5:1.5b-instruct"] < 2.0)
        self.assertTrue(2.5 < por["qwen3:4b-instruct-2507-q4_K_M"] < 3.5)
        self.assertEqual(nn.memoria_modelo_gb({"min_libre_gb": 5}), 5.0)

    def test_con_memoria_libre_entran_los_dos(self):
        with Equipo(libre=6.0):
            self.assertEqual(len(nodo(Path(tempfile.mkdtemp())).modelos_listos()), 2)

    def test_dueno_usando_memoria_solo_el_pequeno(self):
        d = Path(tempfile.mkdtemp())
        with Equipo(libre=4.0):
            nombres = [m["nombre"] for m in nodo(d).modelos_listos()]
        self.assertEqual(nombres, ["qwen2.5:1.5b-instruct"])
        self.assertIn("se salta esta ronda", (d / "registro.jsonl").read_text())

    def test_casi_sin_memoria_ninguno(self):
        with Equipo(libre=2.5):
            self.assertEqual(nodo(Path(tempfile.mkdtemp())).modelos_listos(), [])

    def test_equipo_grande_o_mac_como_antes(self):
        with Equipo(justo=False, libre=0.5):
            self.assertEqual(len(nodo(Path(tempfile.mkdtemp())).modelos_listos()), 2)

    def test_tras_soltar_por_memoria_espera(self):
        d = Path(tempfile.mkdtemp())
        nn.marcar_memoria_justa(d, "préstamo")
        with Equipo(libre=7.0):
            self.assertEqual(nodo(d).modelos_listos(), [])
        self.assertGreater(nn.espera_memoria(d), 25 * 60)
        (d / nn.MARCA_MEMORIA).write_text(json.dumps({"desde": time.time() - nn.ESPERA_MEMORIA - 1}))
        self.assertEqual(nn.espera_memoria(d), 0)

    def test_ronda_se_corta_si_se_acaba_la_memoria(self):
        d = Path(tempfile.mkdtemp())
        n = nodo(d)
        with Equipo(libre=0.6):
            self.assertTrue(n.memoria_corta())
        self.assertGreater(nn.espera_memoria(d), 0)
        with Equipo(libre=1.5):
            self.assertFalse(nodo(Path(tempfile.mkdtemp())).memoria_corta())


class TestPrestar(unittest.TestCase):
    def test_suelta_aunque_la_memoria_sea_nuestra(self):
        # Antes, en Windows, la memoria del préstamo contaba como libre: con 0,7 GB libres no se soltaba.
        with Equipo(libre=0.7):
            self.assertTrue(np_.memoria_apretada([12345]))
        with Equipo(libre=1.5):
            self.assertFalse(np_.memoria_apretada([12345]))   # prestando: margen a la mitad, sigue
            self.assertTrue(np_.memoria_apretada())           # para empezar: hace falta el margen entero

    def test_no_empieza_tras_soltar(self):
        d = Path(tempfile.mkdtemp())
        nn.marcar_memoria_justa(d, "préstamo")
        with Equipo(libre=7.0):
            self.assertIn("necesitó la memoria", np_.motivo_memoria(d))
        with Equipo(justo=False, libre=7.0):
            self.assertIsNone(np_.motivo_memoria(d))


class TestEntrenar(unittest.TestCase):
    def test_no_empieza_sin_hueco(self):
        d = Path(tempfile.mkdtemp())
        with Equipo(libre=4.0):
            self.assertIn("poca memoria", ne.motivo_memoria(d, empezar=True))
        with Equipo(libre=5.0):
            self.assertIsNone(ne.motivo_memoria(d, empezar=True))

    def test_entrenando_para_y_marca(self):
        d = Path(tempfile.mkdtemp())
        with Equipo(libre=0.8):
            self.assertIn("necesita la memoria", ne.motivo_memoria(d))
        self.assertGreater(nn.espera_memoria(d), 0)
        with Equipo(libre=4.5):
            self.assertIn("necesitó", ne.motivo_memoria(d, empezar=True))

    def test_equipo_grande_como_antes(self):
        with Equipo(justo=False, libre=0.5):
            self.assertIsNone(ne.motivo_memoria(Path(tempfile.mkdtemp()), empezar=True))


if __name__ == "__main__":
    unittest.main()
