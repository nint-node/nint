"""El auditor grande (modelo partido) escribe historias en el hueco de la hora, sin quitar tiempo a la auditoría."""
import json, tempfile, unittest
from pathlib import Path

import nint_auditoria_partida as A
import nint_historias as NH


class SrvFalso:
    def __init__(self, texto):
        self.texto, self.llamadas = texto, []

    def generar(self, prompt, n, pensar=False):
        self.llamadas.append((prompt, n, pensar))
        return {"response": self.texto, "abre": "", "cortada": False, "texto_sha256": "x", "tokens": [], "p_tokens": 1,
                "segundos": 600.0}

    def motor(self):
        return "llama.cpp falso"


class Historias(unittest.TestCase):
    def test_escribe_una_por_epoca_con_la_peticion_de_nint_historias(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        clave = Ed25519PrivateKey.generate()
        srv = SrvFalso(json.dumps(NH.EJEMPLOS))
        with tempfile.TemporaryDirectory() as d:
            r = A.historias(srv, Path(d), {"nombre": "qwen4"}, clave, "n", 7)
            self.assertEqual(r["validas"], len(NH.EJEMPLOS))
            self.assertEqual(srv.llamadas[0][0], NH.peticion(3, [], NH.AMBITOS[7 % len(NH.AMBITOS)]))
            self.assertEqual(A.historias(srv, Path(d), {"nombre": "qwen4"}, clave, "n", 7)["estado"], "ya hecha")
            self.assertEqual(len(srv.llamadas), 1)
            fila = json.loads((Path(d) / "historias-7.jsonl").read_text())
            self.assertEqual(fila["tipo"], "historias_partida")     # nunca «respuesta»: no entra en las épocas
            self.assertNotIn("veredicto", fila)


class Hueco(unittest.TestCase):
    def correr(self, dura, revisa=None):
        """Simula red_siempre: 1 época, la tanda dura `dura` s; luego el modelo deja de contestar."""
        t = [0.0]
        epocas = iter([5, 5, 5])
        srv = type("S", (), {})()
        sanos = iter([True, True, True])

        def pedir(_):
            if not next(sanos, False):
                raise OSError("caído")
        srv._pedir = pedir
        hechos = []
        def una():
            t[0] += dura
            return {"estado": "terminada", "epoca": 5}
        orig = A.casos_red
        A.casos_red = lambda *_: (next(epocas, 5), [])
        try:
            A.red_siempre(srv, Path("."), "pub", una, dormir=lambda s: None, hueco=lambda ep: hechos.append(ep) or {"estado": "ok"},
                          reloj=lambda: t[0], revisa=revisa)
        finally:
            A.casos_red = orig
        return hechos

    def test_con_hueco_escribe_una_historia(self):
        self.assertEqual(self.correr(600), [5])

    def test_queda_por_revisar_no_escribe(self):
        self.assertEqual(self.correr(600, revisa=lambda hasta: 3), [])     # revisar al otro grupo va antes

    def test_nada_por_revisar_escribe(self):
        self.assertEqual(self.correr(600, revisa=lambda hasta: 0), [5])

    def test_tanda_larga_no_escribe(self):
        self.assertEqual(self.correr(A.HUECO_HISTORIA + 1), [])


if __name__ == "__main__":
    unittest.main()
