"""Las pruebas pagadas se suben en cuanto están hechas (25 dic), con la orden del guion y solo si hay a dónde."""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nint_nodo as nn


def nodo(t: Path, url: str | None, cfg: dict | None = None):
    (t / "casos.json").write_text("[]")
    (t / "nodo.json").write_text(json.dumps({"nodo": "prueba", "dir": ".", "casos": "casos.json", "modelos": [], **(cfg or {})}))
    if url is not None:
        (t / "url").write_text(url + "\n")
    return nn.Nodo(t / "nodo.json")


class SubirYa(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        os.environ.pop("NINT_SOLO_BAJAR", None); os.environ.pop("NINT_URL", None)

    def test_llama_al_enlace_con_la_url_del_nodo(self):
        n = nodo(self.t, "https://nint.ch")
        with mock.patch.object(subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertTrue(n.subir_ya())
        a = run.call_args[0][0]
        self.assertTrue(a[1].endswith("nint_enlace.py"))
        self.assertEqual(a[2:], ["--config", str((self.t / "nodo.json").resolve()), "--url", "https://nint.ch", "sincronizar"])

    def test_sin_url_no_sube(self):
        n = nodo(self.t, None)
        with mock.patch.object(subprocess, "run") as run:
            self.assertFalse(n.subir_ya())
        run.assert_not_called()

    def test_solo_bajar_y_apagado_no_suben(self):
        for env, cfg in (({"NINT_SOLO_BAJAR": "1"}, None), ({}, {"subir_pronto": False})):
            t = Path(tempfile.mkdtemp())
            n = nodo(t, "https://nint.ch", cfg)
            with mock.patch.dict(os.environ, env), mock.patch.object(subprocess, "run") as run:
                self.assertFalse(n.subir_ya())
            run.assert_not_called()

    def test_si_falla_no_rompe_el_ciclo(self):
        n = nodo(self.t, "https://nint.ch")
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 180)):
            self.assertFalse(n.subir_ya())

    def test_url_por_entorno(self):
        n = nodo(self.t, None)
        with mock.patch.dict(os.environ, {"NINT_URL": "https://nint.ch"}), \
             mock.patch.object(subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertTrue(n.subir_ya())
        self.assertEqual(run.call_args[0][0][-2], "https://nint.ch")


if __name__ == "__main__":
    unittest.main()


class EnElCiclo(unittest.TestCase):
    """Con el ciclo de verdad: se sube justo después de las pruebas pagadas y antes de revisar; sin pruebas, no."""
    def correr(self, hechas: int):
        import time
        with tempfile.TemporaryDirectory() as t:
            n = nodo(Path(t), "https://nint.ch", {"segundos_ciclo": 1000})
            n.ollama = mock.Mock(); n.ollama.version.return_value = "0.1"
            n.motor_nombre, n.motor_local, n.sin_memoria = None, False, None
            for f in ("usar_ollama_propio", "preparar_motor", "evolucionar_motor"):
                setattr(n, f, lambda *a: None)
            n.modelos_listos = lambda: []
            n.votar_escaladas = lambda *a: 0
            n.guardar_estado = lambda: None
            orden = []
            n.verificar_ajenas = lambda *a, **k: orden.append("revisar") or 0
            n.generador = lambda: {1: ({}, "f")}
            n.generar_propias = lambda *a, solo_pruebas=False: orden.append("pruebas" if solo_pruebas else "gen") or (hechas if solo_pruebas else 0)
            with mock.patch.object(nn, "cargar_clave", return_value=None), mock.patch.object(nn, "clase_hardware", return_value="c"), \
                 mock.patch.object(nn, "limite_turno", return_value=None), \
                 mock.patch.object(subprocess, "run", side_effect=lambda *a, **k: orden.append("subir") or mock.Mock(returncode=0)):
                r = n.ciclo()
            self.assertNotIn("error", r)
            return orden, r

    def test_sube_tras_las_pagadas(self):
        orden, r = self.correr(24)
        self.assertEqual(orden[:3], ["pruebas", "subir", "revisar"])
        self.assertTrue(r["subidas_pronto"])

    def test_sin_pagadas_no_sube(self):
        orden, r = self.correr(0)
        self.assertNotIn("subir", orden)
