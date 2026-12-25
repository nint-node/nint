"""20 dic: en un Mac real, Ollama da «candidatas: []» (y el verificador ponía distancia 99) en tres sitios:
la pieza de un emoji, ' <' retenido por si empieza «<|im_end|>», y donde lo más probable es acabar el turno.
Con seguir(): si el modelo, escribiendo solo, saca el mismo token, vale; el fin de turno se tolera FIN_TOLERADO veces."""
import unittest

import nint_nodo as nn


class ComoOllama:
    """Motor de juguete que se porta como Ollama 0.40.21: sin candidatas donde retiene o acaba el turno."""
    def __init__(self, base: str, texto: str, retenidos=(), fines=()):
        self.base, self.texto = base.encode(), texto.encode()
        self.retenidos = [x.encode() for x in retenidos]    # trozos que Ollama no deja ver con num_predict=1
        self.fines = set(fines)                               # posiciones (bytes) donde greedy acabaría el turno

    def _resto(self, texto):
        hecho = texto.encode()[len(self.base):]
        return hecho, (self.texto[len(hecho):] if self.texto.startswith(hecho) else None)

    def top(self, modelo, texto):
        hecho, resto = self._resto(texto)
        if resto is None or not resto or len(hecho) in self.fines or any(resto.startswith(r) for r in self.retenidos):
            return []
        sp = resto.startswith(b" ")
        cuerpo = resto[1:] if sp else resto
        i = min([j for j in (cuerpo.find(b" "), cuerpo.find(b".")) if j > 0] or [len(cuerpo)])
        tok = (b" " if sp else b"") + cuerpo[:i]
        return [{"bytes": list(tok), "logprob": -0.1}, {"bytes": list(b" otra"), "logprob": -3.0}]

    def seguir(self, modelo, texto, n=8):
        hecho, resto = self._resto(texto)
        if resto is None:
            return " otra cosa", False
        if len(hecho) in self.fines or not resto:
            return "", True
        return resto[:24].decode("utf-8", "ignore"), False


def medir(motor, tokens):
    return nn.verificar_tokens(motor, "m", "{p}", "P", tokens)


class TestSinCandidatas(unittest.TestCase):
    def test_emoji_retenido(self):
        m = ComoOllama("P", " step inside 🦟 and 🦟.", retenidos=[" 🦟"])
        r = medir(m, [" step", " inside", " 🦟", " and", " 🦟", "."])
        self.assertEqual((r["sin_encaje"], r["max_gap"]), (0, 0.0))

    def test_menor_retenido(self):
        m = ComoOllama("P", " 61% < 78%", retenidos=[" <"])
        r = medir(m, [" 61%", " < ", "78%"])
        self.assertEqual(r["sin_encaje"], 0)

    def test_fin_de_turno_casi_empate(self):
        texto = " request. I will"
        m = ComoOllama("P", texto, fines={len(" request.")})
        r = medir(m, [" request", ".", " I", " will"])
        self.assertEqual((r["sin_encaje"], r.get("fin_tolerado")), (0, 1))

    def test_fin_de_turno_con_tope(self):
        texto = " a. b. c. d"
        m = ComoOllama("P", texto, fines={len(" a."), len(" a. b."), len(" a. b. c.")})
        r = medir(m, [" a", ".", " b", ".", " c", ".", " d"])
        self.assertEqual(r["max_gap"], 99.0)   # la tercera vez ya no se tolera

    def test_texto_ajeno_sigue_fallando(self):
        m = ComoOllama("P", " step inside 🦟 and", retenidos=[" 🦟"])
        r = medir(m, [" step", " inside", " 🐝", " and"])   # otro emoji: el modelo solo no lo saca
        self.assertEqual(r["max_gap"], 99.0)

    def test_motor_sin_seguir_igual_que_antes(self):
        m = ComoOllama("P", " step inside 🦟", retenidos=[" 🦟"])

        class Viejo:   # motor sin seguir(): como antes, sin candidatas = 99
            top = staticmethod(m.top)
        r = medir(Viejo(), [" step", " inside", " 🦟"])
        self.assertEqual(r["max_gap"], 99.0)

    def test_retenido_necesita_mas_tokens(self):
        class Tardio(ComoOllama):   # con 8 tokens aún no suelta nada; con 32 sí
            def seguir(self, modelo, texto, n=8):
                return ("", False) if n <= 8 else ComoOllama.seguir(self, modelo, texto, n)
        m = Tardio("P", " spaces of 🦟 and", retenidos=[" 🦟"])
        r = medir(m, [" spaces", " of", " 🦟", " and"])
        self.assertEqual(r["sin_encaje"], 0)

    def test_motor_roto_salta_no_rechaza(self):
        class Roto:
            def llamar(self, ruta, datos=None, timeout=900):
                return {"model": "", "done": False}
        o = nn.Ollama("http://x")
        o.llamar = Roto().llamar
        with self.assertRaises(nn.FueraDePlazo):
            nn.verificar_tokens(o, "m", "{p}", "P", [" a"])


class CasiEmpateAlFinal(unittest.TestCase):
    """El fin de turno se mide como cualquier otro token (24 dic: 0,01 de distancia rechazaba respuestas legítimas)."""
    def fin(self, *cands, tokens=("a",)):
        class O:
            top = lambda self, modelo, texto: [{"token": t, "logprob": p, **({"bytes": list(t.encode())} if t else {})} for t, p in cands]
        return nn.termina_bien(O(), "m", "{p}", "p", list(tokens), 10)

    def test_casi_empate_vale(self):
        self.assertTrue(self.fin((" I", -1.036), ("", -1.047), (" Thank", -3.2)))

    def test_lejos_o_sin_fin_no_vale(self):
        self.assertFalse(self.fin((" I", -0.1), ("", -2.5)))
        self.assertFalse(self.fin((" I", -0.1), (" Thank", -0.2)))

    def test_lo_de_siempre(self):
        self.assertTrue(self.fin())   # sin candidatas: el más probable es el fin de turno
        self.assertTrue(self.fin((" I", -0.1), tokens=["a"] * 10))   # llegó al tope


class MotorVacio(unittest.TestCase):
    """24 dic: GPU sin memoria -> Ollama dice "done" con 0 tokens escritos pero con candidatas: el nodo no opina."""
    def ollama(self, r):
        import nint_nodo as nn
        o = nn.Ollama.__new__(nn.Ollama)
        o.llamar = lambda *a, **k: r
        return o

    def test_vacio_con_candidatas_es_motor_roto(self):
        import nint_nodo as nn
        o = self.ollama({"done": True, "model": "m", "response": "", "eval_count": 0,
                         "logprobs": [{"top_logprobs": [{"bytes": [97], "logprob": -0.1}]}]})
        with self.assertRaises(nn.MotorRoto):
            o.top("m", "x")
        with self.assertRaises(nn.MotorRoto):
            nn.termina_bien(o, "m", "{p}", "p", ["a"], 10)

    def test_vacio_sin_candidatas_tambien(self):
        import nint_nodo as nn
        o = self.ollama({"done": True, "model": "m", "response": "", "eval_count": 0, "done_reason": "stop"})
        with self.assertRaises(nn.MotorRoto):
            nn.termina_bien(o, "m", "{p}", "p", ["a"], 10)   # antes: «termina bien» (fin de turno)
        with self.assertRaises(nn.MotorRoto):
            o.seguir("m", "x")

    def test_fin_de_turno_de_verdad(self):   # medido con Ollama: fin de turno = 1 token, texto vacío, "stop"
        o = self.ollama({"done": True, "model": "m", "response": "", "eval_count": 1, "done_reason": "stop"})
        self.assertEqual(o.top("m", "x"), [])
        self.assertEqual(o.seguir("m", "x"), ("", True))

    def test_normal_sigue_igual(self):
        cs = [{"bytes": [97], "logprob": -0.1}]
        o = self.ollama({"done": True, "model": "m", "response": "a", "eval_count": 1, "logprobs": [{"top_logprobs": cs}]})
        self.assertEqual(o.top("m", "x"), cs)
        o = self.ollama({"done": True, "model": "m", "response": "", "eval_count": 1, "logprobs": [{"top_logprobs": []}]})
        self.assertEqual(o.top("m", "x"), [])   # fin de turno o pieza retenida: como siempre


if __name__ == "__main__":
    unittest.main()
