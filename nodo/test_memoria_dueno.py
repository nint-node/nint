"""Laptops básicas (17 dic): en un equipo de menos de 12 GB, NINT mira la memoria que de verdad le queda al
dueño y siempre le deja un margen. Si no cabe, el modelo se salta; si se acaba, se suelta y espera 30 min."""
import json, tempfile, time, unittest
from pathlib import Path

import nint_nodo as nn
import nint_presta as np_
import nint_entrena as ne


class Equipo:
    """Simula un equipo: justo o no, y cuánta memoria libre le queda."""
    def __init__(self, justo=True, libre=6.0, quieto=None):
        self.justo, self.libre, self.quieto = justo, libre, quieto

    def __enter__(self):
        self.orig = nn.equipo_justo, nn.libre_real_gb, nn.sin_usar_s
        nn.sin_usar_s = lambda: self.quieto
        nn.equipo_justo = lambda total=None: self.justo
        nn.libre_real_gb = lambda: self.libre
        return self

    def __exit__(self, *a):
        nn.equipo_justo, nn.libre_real_gb, nn.sin_usar_s = self.orig


def nodo(d: Path):
    n = object.__new__(nn.Nodo)
    n.nombre, n.dir, n.estado, n.estado_path = "yo", d, {}, d / "estado.json"
    # uno pequeño y uno mediano de los que audita un equipo de 8 GB
    modelos = [m for m in json.loads((Path(__file__).parent / "modelos.json").read_text())["modelos"]
               if m["nombre"] in ("qwen2.5:1.5b-instruct", "qwen3:4b-instruct-2507-q4_K_M")]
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
        n = nodo(Path(tempfile.mkdtemp()))
        with Equipo(libre=2.2):
            self.assertEqual(n.modelos_listos(), [])
        self.assertEqual(n.sin_memoria, {"libre_gb": 2.2, "necesita_gb": 2.4})   # lo que dice la ventana

    def test_ocho_gb_con_el_navegador_abierto_trabaja_con_el_pequeno(self):   # 23 dic: antes pedía 3,4 GB
        n = nodo(Path(tempfile.mkdtemp()))
        with Equipo(libre=2.6):
            self.assertEqual([m["nombre"] for m in n.modelos_listos()], ["qwen2.5:1.5b-instruct"])
        self.assertIsNone(n.sin_memoria)
        with Equipo(libre=1.1):                         # con el modelo ya cargado no se corta sola
            self.assertFalse(n.memoria_corta())
        with Equipo(libre=0.45):
            self.assertTrue(n.memoria_corta())

    def test_dueno_ausente_menos_margen_y_al_volver_se_suelta(self):
        n = nodo(Path(tempfile.mkdtemp()))
        with Equipo(libre=2.1, quieto=60):
            self.assertEqual(n.modelos_listos(), [])
        with Equipo(libre=2.1, quieto=nn.AUSENTE_S):
            self.assertEqual(len(n.modelos_listos()), 1)
        with Equipo(libre=0.45, quieto=3600):
            self.assertFalse(n.memoria_corta())
        with Equipo(libre=0.45, quieto=2):
            self.assertTrue(n.memoria_corta())

    def test_suelta_su_propio_modelo_antes_de_medir(self):
        n, eq, pedidos = nodo(Path(tempfile.mkdtemp())), Equipo(libre=1.6), []

        def llamar(ruta, datos=None, timeout=0):
            if ruta == "/api/ps":
                return {"models": [{"name": "qwen2.5:1.5b-instruct"}, {"name": "modelo-del-dueno"}]}
            pedidos.append(datos); eq.libre += 1.4
        n.ollama.llamar = llamar
        orig, nn.time.sleep = nn.time.sleep, lambda s: None
        try:
            with eq:
                self.assertEqual(len(n.modelos_listos()), 1)
        finally:
            nn.time.sleep = orig
        self.assertEqual(pedidos, [{"model": "qwen2.5:1.5b-instruct", "keep_alive": 0}])   # el del dueño no se toca

    def test_el_4b_sigue_dejando_dos_gb_aunque_no_haya_nadie(self):
        with Equipo(libre=4.5, quieto=3600):
            self.assertEqual(len(nodo(Path(tempfile.mkdtemp())).modelos_listos()), 1)

    def test_el_ciclo_apunta_que_falta_memoria(self):
        d = Path(tempfile.mkdtemp())
        nn.crear_clave(d / "clave.pem")
        n = nodo(d)
        n.ollama.version = lambda: "0.40.21"
        n.casos = []
        n.usar_ollama_propio = n.preparar_motor = lambda r: None
        n.motor_nombre = None
        n.evolucionar_motor = lambda c, r: None
        with Equipo(libre=1.5):
            r = n.ciclo()
        self.assertNotIn("error", r)
        self.assertEqual(r["sin_memoria"], {"libre_gb": 1.5, "necesita_gb": 2.4})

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
