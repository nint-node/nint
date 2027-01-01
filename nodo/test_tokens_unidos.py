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


class Forzado:
    """Teacher forcing de juguete: en el paso i (el texto ya escrito son los i primeros tokens guardados) devuelve los
    candidatos que diga cands(i, token_guardado)."""
    def __init__(self, base: str, guardados: list, cands):
        self.base, self.g, self.cands = base.encode(), guardados, cands

    def top(self, modelo, texto):
        hecho = texto.encode()[len(self.base):]
        acc = b""
        for i, t in enumerate(self.g):
            if acc == hecho:
                return self.cands(i, t)
            acc += t.encode()
        return []


class DialogoTolerante(unittest.TestCase):
    """22 dic: en diálogos, el borrador tolera pocos tokens altos; lo visible (tras </think>) sigue estricto."""
    BORRADOR = [f" w{i}" for i in range(300)]
    VISIBLE = [" FINAL", ":", " FAILED"]

    def medir(self, guardados, malos_gap=(), malos_fuera=(), visible_fuera=(), abre="<think>"):
        def cands(i, t):
            if i in malos_fuera or t in visible_fuera:
                return [{"bytes": list(b" otro"), "logprob": -0.1}]          # el guardado ni sale en el top
            if i in malos_gap:                                               # sale, pero a 1,6 del primero
                return [{"bytes": list(b" otro"), "logprob": -0.1}, {"bytes": list(t.encode()), "logprob": -1.7}]
            return [{"bytes": list(t.encode()), "logprob": -0.1}]
        return nn.verificar_tokens(Forzado("P" + abre, guardados, cands), "m", "{p}" + abre, "P", guardados, None, 1.2)

    def test_casi_empates_del_borrador_pasan_y_lo_visible_es_estricto(self):
        g = self.BORRADOR + ["</think>", "\n\n"] + self.VISIBLE
        mt = self.medir(g, malos_gap={5, 50, 120, 200}, malos_fuera={77})
        self.assertEqual((mt["pasos_pensamiento"], mt["sobre"], mt["fuera"], mt["max_gap_visible"]), (301, 4, 1, 0.0))
        self.assertGreater(mt["max_gap"], 1.2)                  # con la regla de siempre se rechazaba
        self.assertTrue(nn.dialogo_aceptable(mt, 1.2))
        mt = self.medir(g, visible_fuera={" FAILED"})            # tocar la línea FINAL: fuera
        self.assertFalse(nn.dialogo_aceptable(mt, 1.2))

    def test_borrador_retocado_se_caza(self):
        g = self.BORRADOR + ["</think>"] + self.VISIBLE
        mt = self.medir(g, malos_fuera={10, 11, 12, 13, 14})     # cinco palabras cambiadas
        self.assertFalse(nn.dialogo_aceptable(mt, 1.2))
        mt = self.medir(g, malos_gap=set(range(0, 300, 30)))     # 10 de 300 altos: más del 2 %
        self.assertFalse(nn.dialogo_aceptable(mt, 1.2))

    def test_solo_es_borrador_lo_que_va_entre_sus_marcas(self):
        ok = lambda g, **k: nn.dialogo_aceptable(self.medir(g, **k), 1.2)
        g = [" hola", "<think>", " a", " b", "</think>"] + self.VISIBLE
        self.assertTrue(ok(g, abre="", malos_fuera={2}))
        self.assertFalse(ok(g, abre="", malos_fuera={0}))        # antes del borrador: visible
        self.assertFalse(ok(g, abre="", malos_fuera={4}))        # la marca que lo cierra también tiene que ser del modelo
        self.assertFalse(ok(["<think>uno dos tres</think> cuatro"] + self.VISIBLE, abre="", malos_fuera={0}))   # no es un token
        self.assertFalse(ok([" uno dos tres"] + self.BORRADOR + ["</think>"], malos_fuera={0}))

    def test_casi_empate_con_el_fin_es_un_solo_token(self):
        class Fin:
            top = lambda s, m, t: [] if t.endswith((" fin", " luego")) else [{"bytes": list(b" fin"), "logprob": -0.1}]
            seguir = lambda s, m, t, n=None: ("", True)
        medir = lambda x: nn.verificar_tokens(Fin(), "m", "{p}", "P", [" fin", x], None, 1.2)["max_gap"]
        self.assertEqual(medir(" luego"), 0.0)
        self.assertEqual(medir(" luego sigue otra frase"), 99.0)

    def test_sin_borrador_todo_estricto(self):
        mt = self.medir(self.BORRADOR, malos_gap={5})
        self.assertEqual(mt["pasos_pensamiento"], 0)
        self.assertFalse(nn.dialogo_aceptable(mt, 1.2))
        self.assertTrue(nn.dialogo_aceptable({"max_gap": 0.5, "sin_encaje": 0}, 1.2))   # medida vieja: regla de siempre


if __name__ == "__main__":
    unittest.main()
