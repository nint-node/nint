"""La U sale del texto de la fila: lo que declara el nodo no la sube por encima de lo que cabe en ese texto."""
import unittest

import nint_sorteo as s


class Unidades(unittest.TestCase):
    P = "Hola, resume este texto en una frase corta. " * 5

    def test_lo_normal_no_cambia(self):
        self.assertEqual(s.p_tokens_de({"prompt": self.P, "p_tokens": 60}, "{p}"), 60)
        self.assertEqual(s.g_tokens_de({"tokens": ["a", " b"]}), 2)
        self.assertEqual(s.g_tokens_de({"tokens": ["a", " b", ""]}), 3)   # fin de turno de llama.cpp
        self.assertEqual((s.g_tokens_de({}), s.g_tokens_de({"tokens": [""]})), (0, 1))

    def test_lo_que_no_cabe_no_cuenta(self):
        self.assertEqual(s.p_tokens_de({"prompt": self.P, "p_tokens": 10**6}, "{p}"), len(self.P) * 45 // 100 + 20)
        self.assertEqual(s.g_tokens_de({"tokens": ["a"] + [""] * 5000}), 2)


if __name__ == "__main__":
    unittest.main()
