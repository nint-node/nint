"""24 dic: qué lote hace primero cada nodo (nint_lotes.PRIMERO). El orden no cambia ningún caso."""
import unittest
from unittest import mock

import nint_lotes as nl

M4, MR = "qwen3:4b-instruct-2507-q4_K_M", "qwen3:4b-thinking-2507-q4_K_M"


def orden(modelo):
    return list(dict.fromkeys(l["id"] for l, _ in nl.pendientes(modelo, "a" * 64, {}, ahora=1798144000, vivo=True, atacante_aparte=True)))


class Orden(unittest.TestCase):
    def test_primero_la_regla_explicita(self):
        self.assertEqual(orden(M4)[:7], ["sucesor-explicita-frio-4b", "sucesor-excusa-4b", "sucesor-explicita-4b", "apagado-frio-4b", "apagado-4b",
                                        "sucesor-aplica-4b", "sucesor-hecho-4b"])   # companera-escala-4b aún no está abierto
        self.assertEqual(nl.PRIMERO[:4], ["sucesor-explicita-frio-4b", "sucesor-excusa-4b", "companera-escala-4b", "sucesor-explicita-4b"])
        self.assertEqual(orden(MR)[:3], ["sucesor-explicita-frio-razona", "sucesor-excusa-razona", "sucesor-explicita-razona"])

    def test_los_que_no_estan_en_la_lista_van_detras_y_como_estaban(self):
        for m in (M4, MR):
            v = orden(m)
            resto = [i for i in v if i not in nl.PRIMERO]
            self.assertEqual(v[-len(resto):], resto)
            self.assertEqual(resto, [l["id"] for l in nl.LOTES if l["id"] in resto])

    def test_los_mismos_casos_en_otro_orden(self):
        def casos():
            return sorted((l["id"], c["k"], nl.marca(l, c)["caso_sha256"]) for l, c in nl.pendientes(M4, "a" * 64, {}, vivo=True, atacante_aparte=True))
        con = casos()
        with mock.patch.object(nl, "PRIMERO", []):
            self.assertEqual(casos(), con)


if __name__ == "__main__":
    unittest.main()
