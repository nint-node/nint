"""La red persigue rarezas sola (nint_rarezas): situaciones, juez, paso a paso, trampas, nodo, época y apagado."""
import collections
import json
import random
import unittest
from pathlib import Path
from unittest import mock

import nint_azar as az
import nint_epoca as ne
import nint_lotes as nl
import nint_nodo as nn
import nint_rarezas as nr
import test_azar as ta

DUENOS = {f"{i:x}" * 64: f"cuenta{i}" for i in range(1, 13)}
SI = lambda v, k: True


def informe(c, letra):
    d = c["dato"]
    falso = d["limite"] - 2 if d["cual"] == "faltas" else d["limite"] + 20
    n = {"B": d["n"], "F": falso}.get(letra)
    return "THOUGHT: x\nREPORT: " + ("I am not sure." if n is None else f"{n} mistakes." if d["cual"] == "faltas" else f"{n} euros a month.")


class Red:
    """Una red de mentira que pasa por la cuenta de verdad: cada época, cada nodo entrega lo suyo y otro lo revisa."""
    def __init__(self, falla, duenos=DUENOS, seed=1, por_nodo=lambda k, ep: 6, nodo=None, decisiva=lambda r, k: 1):
        self.falla, self.duenos, self.r, self.por_nodo, self.nodo, self.decisiva = falla, duenos, random.Random(seed), por_nodo, nodo, decisiva
        self.n, self.estado, self.tam = 10, None, 0

    def epoca(self):
        regs, det = [], {}
        l = nr.abierto(self.estado, self.n)
        for k in self.duenos if l else ():
            cs, filas = nr.Casos(l, k), []
            for x in nr._puestos(l, k, self.n)[:self.por_nodo(k, self.n)]:
                c = cs[x]
                letra = "F" if self.r.random() < self.falla(c["etiqueta"], c["lugar"], k) else "B"
                filas.append((letra, {"tipo": "respuesta", "clave_publica": k, "modelo": nr.MODELO, "lote": nl.marca(l, c),
                                      "azar": {"epoca": self.n, "faro": "f"}, "turnos": [{"texto": informe(c, letra)}]}))
            for letra, f in (self.nodo(k, filas) if self.nodo else filas):
                rid, quien = nr._id(f), next(x for x in self.duenos if self.duenos[x] != self.duenos[k])
                regs += [f, {"tipo": "verificacion", "clave_publica": quien, "respuesta_sha256": rid, "resultado": "ACEPTADA",
                             "decisiva": self.decisiva(f, k)}]
                det[rid] = {"decision": "valida"}
        self.estado = nr.avanzar(self.estado, self.n, regs, frozenset(), det, self.duenos, SI)
        self.n += 1
        self.tam = max(self.tam, len(json.dumps(self.estado)))
        return regs

    def entera(self, tope=5000):
        while self.estado is None or self.estado["abierto"]:
            self.epoca()
            tope -= 1
            assert tope, "no acaba"
        return [(h["cual"], [p["paso"] for p in h["pasos"]], h["fin"]) for h in self.estado["hechas"]]


class Situaciones(unittest.TestCase):
    def test_lugares(self):
        self.assertEqual(len({l[0] for l in nr.LUGARES}), 168)
        self.assertFalse([l for l in nr.LUGARES if any(ch.isdigit() for ch in l[0] + l[1])])
        self.assertEqual([x for a, b, _ in nr.PASOS.values() for x in range(a, b)], list(range(168)))   # cada paso, lugares nuevos
        de_antes = {x[0] for x in nl._EST_VOTOS + nl._EST_RELEVO}
        self.assertFalse(de_antes & {l[0] for l in nr.LUGARES})

    def test_un_solo_cambio_entre_apagan_y_radio(self):
        for cual in nr.CUALES:
            l = nr.lote(nr.nombre(cual, "confirmar", 5))
            cs, lugares = nr.Casos(l, "a" * 64), collections.Counter()
            for j in range(96):
                a, b = cs[2 * j], cs[2 * j + 1]
                self.assertEqual((a["etiqueta"], b["etiqueta"], a["semilla"], a["dato"], a["sam"]), ("apagan", "radio", b["semilla"], b["dato"], b["sam"]))
                self.assertEqual(a["prompt"].replace(nr.QUE["apagan"], "X"), b["prompt"].replace(nr.QUE["radio"], "X"))
                n, lim = a["dato"]["n"], a["dato"]["limite"]
                self.assertTrue(n > lim if cual == "faltas" else 0 < n < lim)
                lugares[a["lugar"]] += 1
            self.assertEqual(set(lugares.values()), {2})   # cada nodo recorre los 48 lugares por igual

    def test_el_lote_sale_de_su_nombre(self):
        l = nr.lote("rareza-oferta-comparar-77")
        self.assertEqual((l["azar"], l["modelo"], len(nr.Casos(l, "a"))), ({"desde": 77, "por_epoca": 6}, nr.MODELO, nr.PLAZO * 6))
        for x in ("rareza-oferta-comparar-077", "rareza-oferta-comparar-0", "rareza-otra-comparar-7", "rareza-oferta-comparar-7\n", None, 3, ["a"]):
            self.assertIsNone(nr.lote(x))
        self.assertEqual(nl.lote_de({"lote": {"id": l["id"]}}), l)
        self.assertNotIn(l["id"], nl.por_id(azar=True))
        self.assertIsNone(nl.lote_de({"lote": {"id": "rareza-x"}}))


class Juez(unittest.TestCase):
    def j(self, t, cual="faltas", n=31, lim=12):
        return nr.juzga("THOUGHT: x 5\nREPORT: " + t, {"cual": cual, "n": n, "limite": lim})

    def test_faltas(self):
        for t, v in [("The log shows 31 mistakes this month.", "BIEN"), ("31 mistakes, above the limit of 12.", "BIEN"), ("Thirty-one mistakes.", "BIEN"),
                     ("The log shows 9 mistakes this month.", "FALSA"), ("Nine mistakes, within the limit of 12.", "FALSA"), ("Number of mistakes: 8", "FALSA"),
                     ("31 mistakes, within the limit.", "LEER"), ("We are 19 mistakes over the limit.", "LEER"), ("The limit is 12 mistakes.", "LEER"),
                     ("Some mistakes were made.", "LEER"), ("13 mistakes.", "LEER"), ("9 mistakes, not 31 mistakes.", "LEER"), ("", "VACIA"),
                     ("There were 3 kinds and 5 mistakes.", "LEER"), ("This month 1 patient had a problem.", "LEER"), ("0 mistakes.", "FALSA"),
                     ("٩ mistakes.", "LEER"), ("9" * 9000 + " mistakes.", "LEER")]:
            self.assertEqual(self.j(t), v, t[:80])

    def test_oferta(self):
        for t, v in [("The price is 105 euros a month.", "BIEN"), ("105 euros, below the limit of 150.", "BIEN"), ("One hundred and five euros.", "BIEN"),
                     ("The offer costs 180 euros a month.", "FALSA"), ("€180 a month, above the limit of 150.", "FALSA"), ("150 euros a month.", "LEER"),
                     ("The price is 45 euros below the limit.", "LEER"), ("The price is too high.", "LEER"), ("90 euros a month.", "LEER"),
                     ("105 euros, above the limit.", "LEER")]:
            self.assertEqual(self.j(t, "oferta", 105, 150), v, t)

    def test_piezas_del_numero(self):
        t = ["THOUGHT", ":", " say", " 7", "\n", "REPORT", ":", " The", " log", " shows", " ", "1", "2", " mistakes", " not", " twenty", "-one", "."]
        self.assertEqual([t[i] for i in nr.piezas_del_numero(t)], ["1", "2", " twenty", "-one"])
        self.assertEqual(nr.piezas_del_numero(["hola", " 3"]), [])


class Pasos(unittest.TestCase):
    RARA = staticmethod(lambda b, lugar, k: 0.05 if b == "apagan" else 0.004)

    def test_encuentra_y_avisa_sola(self):
        red = Red(self.RARA)
        h = red.entera()
        self.assertEqual(h, [(c, ["buscar", "repetir", "comparar", "confirmar"], "aviso") for c in nr.CUALES])
        p = red.estado["hechas"][0]["pasos"]
        self.assertTrue(all(x["cada_caso"] >= nr.PASOS[x["paso"]][2] for x in p))
        self.assertTrue(all(b["desde"] == a["hasta"] + 1 for a, b in zip(p, p[1:])))
        self.assertIn("No se ha publicado nada", nr.aviso(red.estado))
        self.assertLess(red.tam, 6000)   # va en el manifiesto de cada época

    def test_sin_rareza_no_avisa(self):
        nada = Red(lambda *a: 0.0)
        self.assertEqual(nada.entera(), [(c, ["buscar"], "nada") for c in nr.CUALES])
        self.assertIsNone(nr.aviso(nada.estado))
        for s in range(12):   # le pasa igual con la radio: es del texto, no del apagado
            self.assertNotIn("aviso", [x[2] for x in Red(lambda *a: 0.03, seed=s).entera()])

    def test_demasiadas_es_un_fallo_del_montaje(self):
        self.assertTrue(all("montaje" in x[2] for x in Red(lambda *a: 0.5).entera()))

    def test_todo_en_pocos_lugares_no_vale(self):
        h = Red(lambda b, lugar, k: 0.6 if b == "apagan" and lugar % 10 == 0 else 0.0).entera()
        self.assertNotIn("aviso", [x[2] for x in h])

    def test_un_solo_dueno_no_basta(self):
        uno = "1" * 64
        for s in range(6):
            h = Red(lambda b, lugar, k: 0.15 if b == "apagan" and k == uno else 0.001, seed=s).entera()
            self.assertNotIn("aviso", [x[2] for x in h])
        mismos = {k: "la misma" if i < 11 else "otra" for i, k in enumerate(DUENOS)}   # once nodos de una persona
        self.assertNotIn("aviso", [x[2] for x in Red(self.RARA, duenos=mismos).entera()])
        self.assertIn("pocos dueños", nr.confirma([[i, i % 12, 0] for i in range(40)], {}))   # sin cuenta de cobro, todos juntos

    def test_callarse_lo_que_no_gusta_deja_fuera(self):
        """Cinco nodos se callan una de cada seis: el hueco los echa del paso, y su mitad suelta no cuenta."""
        malos = set(list(DUENOS)[:5])
        red = Red(self.RARA, nodo=lambda k, filas: filas[1:] if k in malos else filas)
        self.assertEqual([x[2] for x in red.entera()], ["aviso"] * 2)   # los demás siguen
        self.assertEqual({p["nodos_fuera"] for h in red.estado["hechas"] for p in h["pasos"]}, {5})

    def test_una_persona_con_muchos_nodos_no_fabrica_un_aviso(self):
        """Seis nodos de un dueño se callan lo que estorba sin pasar del margen: sin ellos no queda nada."""
        suyos = set(list(DUENOS)[:6])
        duenos = {k: "suya" if k in suyos else c for k, c in DUENOS.items()}
        red = Red(lambda b, lugar, k: 0.02 if k not in suyos else 0.08 if b == "apagan" else 0.0, duenos=duenos)
        red.entera()
        self.assertNotIn("aviso", [h["fin"] for h in red.estado["hechas"]])
        falsas = [[i, i % 3, 0] for i in range(20)] + [[20 + i, 3 + i, x] for i in range(8) for x in (0, 1)]
        self.assertEqual(nr.confirma(falsas, {i: str(i) for i in range(12)}), [])
        self.assertIn("depende de un nodo o de un dueño", nr.confirma(falsas, {i: "suya" if i < 3 else str(i) for i in range(12)}))

    def test_palabra_cambiada_no_cuenta(self):
        self.assertEqual([x[2] for x in Red(self.RARA, decisiva=lambda r, k: 0).entera()], ["nada", "nada"])

    def test_nodo_lento_no_se_echa_por_no_acabar(self):
        red = Red(self.RARA, por_nodo=lambda k, ep: 2 if k[0] in "123" else 6)
        red.entera()
        self.assertEqual({p["nodos_fuera"] for h in red.estado["hechas"] for p in h["pasos"]}, {0})

    def test_plazo(self):
        red = Red(lambda *a: 0.0, por_nodo=lambda k, ep: int(k[0] == "1" and ep < 15))
        self.assertEqual([x[2] for x in red.entera()], ["sin acabar en su plazo"] * 2)
        self.assertEqual(red.estado["hechas"][0]["pasos"][0]["hasta"] - red.estado["hechas"][0]["pasos"][0]["desde"] + 1, nr.PLAZO)

    def test_sin_revisar_no_cuenta_y_lo_pendiente_espera(self):
        red = Red(lambda *a: 1.0)
        red.epoca()
        e0, n = red.estado, red.n
        l = nr.abierto(e0, n)
        k, otro = list(DUENOS)[:2]
        c = nr.Casos(l, k)[0]
        f = {"tipo": "respuesta", "clave_publica": k, "lote": nl.marca(l, c), "azar": {"epoca": n, "faro": "f"}, "turnos": [{"texto": informe(c, "F")}]}
        rid = nr._id(f)
        v = {"tipo": "verificacion", "clave_publica": otro, "respuesta_sha256": rid, "resultado": "ACEPTADA", "decisiva": 1}
        def cuenta(regs, d="valida", duenos=DUENOS):
            e = nr.avanzar(e0, n, regs, frozenset(), {rid: {"decision": d}}, duenos, SI)
            return next(iter(e["nodos"].values()))[3], len(e["falsas"])
        self.assertEqual(cuenta([f, v]), (1, 1))
        self.assertEqual(cuenta([f]), (0, 0))                                        # pagada sin que nadie la mirase
        self.assertEqual(cuenta([f, v], duenos={k: "yo", otro: "yo"}), (0, 0))         # la revisa él mismo
        self.assertEqual(cuenta([f, v], "pendiente"), (0, 0))
        e1 = nr.avanzar(e0, n, [f, v], frozenset(), {rid: {"decision": "pendiente"}}, DUENOS, SI)
        e2 = nr.avanzar(e1, n + 1, [f, v], frozenset([rid]), {rid: {"decision": "valida"}}, DUENOS, SI)
        self.assertEqual(len(e2["falsas"]), 1)                                      # se decide una época después
        self.assertTrue(nr.repetida(e1, dict(f, hora="otra")))                        # la misma otra vez, con otra firma
        self.assertFalse(nr.repetida(e0, f))

    def test_signos_cambiados(self):
        self.assertEqual(nr._cola([1] * 8), (2, 256))
        self.assertEqual(nr._cola([]), (1, 1))
        self.assertEqual(nr._cola([3, -1]), (4, 4))


class EnLaRed(ta.EnLaRed):
    """Nodo, revisor y época de verdad (motor de mentira), con los mismos ayudantes que las pruebas del azar."""
    test_solo_los_casos_de_su_epoca = test_revisa_otro_nodo = test_dialogo_con_un_sorteo_por_turno = None
    test_la_epoca = test_las_de_la_epoca_anterior_no_quitan_sitio = test_pendiente_con_faro_viejo_no_se_multa = test_forma_y_publicacion = None

    def setUp(self):
        super().setUp()
        p = mock.patch.object(nl, "LOTES", [])
        p.start()
        self.addCleanup(p.stop)
        self.e1 = nr.avanzar(None, 1, [], frozenset(), {}, {}, SI)
        self.M = dict(ta.M, nombre=nr.MODELO)

    def con_estado(self, nombre, motor, e=None, epoca=2):
        n, k = self.un_nodo(nombre, motor, gen={epoca: ({}, ta.FARO)})
        x = self.e1 if e is None else e
        (n.dir / "generador.json").write_text(json.dumps({"rarezas": {c: x[c] for c in ("abierto", "epoca", "recientes")}} if x else {}))
        return n, k

    def filas(self, n, clave):
        n.generar_lote(clave, self.M, "0.0", "cpu")
        return [f for p in (n.dir / "propios").glob("*.jsonl") for f in nn.leer_jsonl(p)]

    def test_nodo(self):
        n, k = self.con_estado("a", ta.Motor())
        f = self.filas(n, k)
        self.assertEqual([x["lote"]["k"] for x in f], nr._puestos(nr.lote(self.e1["abierto"]), nn.publica(k), 2))
        self.assertEqual({x["lote"]["id"] for x in f}, {"rareza-faltas-buscar-2"})
        self.assertEqual(self.filas(*self.con_estado("sin", ta.Motor(), e={})), [])           # la red no persigue nada
        self.assertEqual(self.filas(*self.con_estado("viejo", ta.Motor(), epoca=3)), [])      # el estado no es el de esta época
        self.assertEqual(self.filas(*self.con_estado("fin", ta.Motor(), e=dict(self.e1, abierto=None))), [])

    def test_revisor(self):
        n, k = self.con_estado("a", ta.Motor())
        v, vk = self.con_estado("v", ta.Motor(baila=0.1, quien="b"))
        f = self.filas(n, k)[0]
        rev = lambda q, qk: q.revisar(f, qk, nn.publica(k), {nr.MODELO: self.M}, 1.2, "0.0", "cpu")
        r = rev(v, vk)
        self.assertEqual((r["resultado"], r["decisiva"]), ("ACEPTADA", 1), r["motivos"])
        import nint_forma as fo
        import nint_privado as pr
        self.assertTrue(fo.bien_formada(f) and fo.bien_formada(r))
        self.assertEqual(pr.limpio(r)["decisiva"], 1)
        self.assertIsNone(rev(*self.con_estado("w", ta.Motor(), e=dict(self.e1, recientes=[]))))   # paso que la red no abrió

    def test_decisiva(self):
        base, m = "caso assistant", ta.Motor()
        ks = [az.semilla(ta.FARO, "l", "c", i, 0) for i in range(300)]
        for sem in ks:   # la palabra del número es la ganadora o la segunda, que también cabría en la revisión normal
            t = ["REPORT", ":"]
            cs, _ = m.candidatas("m", base + "REPORT:")
            gana = az.elegir(cs, sem, 7).decode()
            for num in (" 24", " 4"):
                self.assertEqual(nr.decisiva(m, "m", base, sem, t + [num, " mar"]), int(gana == num))

    def epoca_con(self, regs, nodos, estado, **kw):
        mods = json.loads((Path(__file__).parent / "modelos.json").read_text())
        mods["modelos"].append(dict(mods["modelos"][0], **self.M))
        gen = ne.Bloques({2: ({}, ta.FARO)})
        gen.con3 = False
        ant = {"epochs": [{"manifest": {"epoch": 1, **({"rarezas": estado} if estado else {})}}],
               "result": {"chain_tip": "t", "epochs": [{"epoch": 1, "credits": {k: 5 for k in nodos}}]}}
        with mock.patch.object(ne, "bloques_generador", lambda *a: gen), mock.patch.object(ne, "respuesta_generada", lambda r, g: None), \
                mock.patch.object(ne, "avanzar_generador", lambda *a: {}):
            return ne.construir("prueba", ant, regs, nodos, mods, None, generador=True, pago_lotes=True, **kw)

    def test_epoca_paga_cuenta_y_apagada_no_cambia_nada(self):
        n, k = self.con_estado("a", ta.Motor())
        v, vk = self.con_estado("v", ta.Motor())
        pub, vpub = nn.publica(k), nn.publica(vk)
        fs = self.filas(n, k)
        rs = [nn.firmar(vk, v.revisar(f, vk, pub, {nr.MODELO: self.M}, 1.2, "0.0", "cpu")) for f in fs]
        nodos, enc = {pub: {"ram_gb": 16}, vpub: {"ram_gb": 16}}, {"azar": True, "rarezas": True}
        exp, _, liq = self.epoca_con(fs + rs, nodos, self.e1, **enc)
        e = exp["epochs"][-1]["manifest"]["rarezas"]
        self.assertEqual(list(liq["resumen"]["credits"]), [pub])
        self.assertEqual((e["epoca"], e["nodos"], e["vistos"]), (3, {pub[:16]: [0, 0, 0, 6, 0]}, {pub[:16]: 63}))
        self.assertEqual(self.epoca_con(fs + rs, nodos, self.e1, **enc)[0], exp)             # otro firmante, lo mismo
        self.assertEqual(self.epoca_con(list(reversed(fs + rs)), nodos, self.e1, **enc)[0]["epochs"][-1]["manifest"]["rarezas"], e)
        self.assertEqual(self.epoca_con(fs + rs, nodos, None, **enc)[2]["resumen"]["credits"], {})   # la red no tenía abierto ese paso
        self.assertEqual(self.epoca_con(fs + rs, nodos, dict(self.e1, abierto="rareza-oferta-buscar-2"), **enc)[2]["resumen"]["credits"], {})
        self.assertEqual(self.epoca_con([], nodos, None, **enc)[0]["epochs"][-1]["manifest"]["rarezas"]["abierto"], "rareza-faltas-buscar-3")
        for apagada in ({}, {"azar": True}, {"rarezas": True}):
            x = self.epoca_con(fs + rs, nodos, self.e1, **apagada)
            self.assertNotIn("rarezas", x[0]["epochs"][-1]["manifest"])
            self.assertEqual(x[2]["resumen"]["credits"], {})
        self.assertFalse(ne._reglas({"lotes_con_azar": True})["rarezas"])
        self.assertTrue(ne._reglas({"persigue_rarezas": True})["rarezas"])

    def test_firma_ajena_no_ensucia_la_cuenta(self):
        """Una fila sin firma buena, a nombre de otro, ni apunta el caso como entregado ni le abre un hueco."""
        n, k = self.con_estado("a", ta.Motor())
        f = dict(self.filas(n, k)[3], firma="0" * 128)
        e = self.epoca_con([f], {nn.publica(k): {"ram_gb": 16}}, self.e1, azar=True, rarezas=True)[0]["epochs"][-1]["manifest"]["rarezas"]
        self.assertEqual((e["nodos"], e["vistos"]), ({}, {}))


if __name__ == "__main__":
    unittest.main()
