"""Ollama a veces guarda como UN token varios del modelo: las piezas de un emoji, o ' <' + ' ' (retiene ' <' por si
empieza «<|im_end|>»). El verificador debe aceptarlos comprobando pieza a pieza, sin abrir la puerta a texto ajeno."""
import unittest

import nint_nodo as nn


class Falso:
    """Motor de juguete: el modelo «de verdad» genera estas piezas (bytes), una por paso."""
    def __init__(self, base: str, piezas: list):
        self.base, self.piezas = base.encode(), piezas

    def top(self, modelo, texto):
        hecho = texto.encode()[len(self.base):]
        acc = b""
        for p in self.piezas:
            if acc == hecho:
                return [{"bytes": list(p), "logprob": -0.1}, {"bytes": list(b" otra"), "logprob": -3.0}]
            acc += p
        return []   # fin de turno


class TestTokensUnidos(unittest.TestCase):
    def medir(self, piezas, guardados):
        base = "P"
        return nn.verificar_tokens(Falso(base, piezas), "m", "{p}", base, guardados)

    def test_emoji_partido_en_piezas(self):
        emoji = " 🦟".encode()
        piezas = [b" Hola", emoji[:3], emoji[3:4], emoji[4:], b" fin"]
        r = self.medir(piezas, [" Hola", " 🦟", " fin"])
        self.assertEqual((r["sin_encaje"], r["max_gap"]), (0, 0.0))

    def test_parada_retenida(self):
        r = self.medir([b" 61%", b" <", b" ", b"78%"], [" 61%", " < ", "78%"])
        self.assertEqual((r["sin_encaje"], r["max_gap"]), (0, 0.0))

    def test_texto_ajeno_sigue_fallando(self):
        r = self.medir([b" Hola", b" fin"], [" Hola", " trampa", " fin"])
        self.assertEqual(r["max_gap"], 99.0)
        r = self.medir([b" 61%", b" <", b" ", b"78%"], [" 61%", " <X", "78%"])   # principio bueno, resto ajeno
        self.assertEqual(r["max_gap"], 99.0)

    def test_emoji_seguido_de_texto_inventado(self):
        emoji = " 🦟".encode()
        piezas = [b" Hola", emoji[:3], emoji[3:4], emoji[4:], b" fin"]
        r = self.medir(piezas, [" Hola", " 🦟 y aquí cualquier cosa", " fin"])   # solo cierra el carácter; lo demás se mira
        self.assertEqual(r["max_gap"], 99.0)
        r = self.medir(piezas, [" Hola", " \xf0\x9fZZ".encode("latin-1").decode("utf-8", "replace"), " fin"])
        self.assertEqual(r["max_gap"], 99.0)

    def test_tope_de_piezas(self):
        piezas = [bytes([0x61 + i]) for i in range(20)]
        r = self.medir(piezas, ["".join(chr(0x61 + i) for i in range(20))])   # 20 piezas en un solo token: no
        self.assertEqual(r["max_gap"], 99.0)
        r = self.medir(piezas[:8], ["".join(chr(0x61 + i) for i in range(8))])
        self.assertEqual(r["max_gap"], 0.0)

    def test_faltan_utf8(self):
        e = "🦟".encode()
        self.assertEqual([nn._faltan_utf8(b"a" + e[:k]) for k in range(5)], [0, 3, 2, 1, 0])


if __name__ == "__main__":
    unittest.main()
