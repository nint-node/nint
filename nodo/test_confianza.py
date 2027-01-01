"""Confianza ganada con el trabajo (nint_confianza, red.json "confianza", apagada por defecto)."""
import json, tempfile, unittest
from pathlib import Path

import nint_confianza as nc
import nint_epoca as ne
import nint_nodo as nn
import nint_sorteo as s
from test_sorteo import Base, MODELOS

D = lambda k: k


def red(n=5, **otros):
    """n nodos veteranos que revisan, más los que se pidan."""
    e = nc.estado_inicial({**{f"h{i}": {"prestado": False} for i in range(n)}, **otros})
    for k in e["nodos"]:
        e["nodos"][k]["r"] = 1
    return e


def encendida(e):
    """El mismo estado, ya pasadas las primeras épocas."""
    return dict(e, desde=-nc.ENTRADA)


class Reglas(unittest.TestCase):
    def test_se_gana_y_se_pierde(self):
        self.assertFalse(nc.de_confianza({"v": "1" * (nc.VENTANA - 1)}))
        self.assertTrue(nc.de_confianza({"v": "1" * (nc.VENTANA - 3) + "000"}))
        self.assertFalse(nc.de_confianza({"v": "1" * (nc.VENTANA - 4) + "0000"}))
        self.assertFalse(nc.de_confianza(None))

    def test_una_de_ocho_y_al_menos_una(self):
        e = red(2, nuevo={"prestado": True})
        x = nc.elegidas({f"r{i}": "h0" for i in range(4000)}, "f", e)
        self.assertTrue(430 < sum(x.values()) < 570)
        self.assertEqual(sum(nc.elegidas({"a": "h0", "b": "h0"}, "f", e).values()) >= 1, True)
        self.assertEqual(set(nc.elegidas({f"r{i}": "nuevo" for i in range(50)}, "f", e).values()), {3})

    def test_nunca_el_autor_ni_su_dueno(self):
        e = red(5)
        dueno = lambda k: "x" if k in ("h0", "h1") else k
        for i in range(200):
            self.assertIn(nc.otro_revisor(f"r{i}", "f", [], "h0", set(e["nodos"]), e, 1, dueno), ("h2", "h3", "h4"))

    def test_los_dialogos_se_sortean_entre_quienes_los_miden(self):
        e = red(6)
        nodos = {k: {"prestado": False} for k in e["nodos"]}
        aut = {f"r{i}": "h0" for i in range(60)}
        def salen(midieron, ep=2, e=e):
            datos = {r: (k, [], set(nodos), set()) for r, k in aut.items()}
            _, _, quien, nuevo = nc.liquidar(datos, set(nodos), e, nodos, ep, "f", D, frozenset(aut), set(aut), midieron, trabajaron=set(nodos))
            return {k for ks in quien.values() for k in ks}, nuevo
        ks, nuevo = salen({"h1", "h2"})
        self.assertEqual(ks, {"h1", "h2"})
        self.assertGreater(len(salen(set())[0]), 2)                             # nadie los mide: como antes
        nuevo["abiertas"], nuevo["tandas"] = {}, {}
        self.assertEqual(salen(set(), 2 + nc.ACTIVO, nuevo)[0], {"h1", "h2"})   # se recuerda quién los mide
        self.assertGreater(len(salen(set(), 3 + nc.ACTIVO, nuevo)[0]), 2)

    def test_los_recien_llegados_no_revisan_a_otros(self):
        e = red(4, **{f"n{i}": {"prestado": True} for i in range(50)})
        salen = {nc.otro_revisor(f"r{i}", "f", [], "h0", set(e["nodos"]), e, 1, D) for i in range(300)}
        self.assertEqual(salen, {"h1", "h2", "h3"})

    def test_repartirse_en_claves_no_da_mas_turnos(self):
        e = red(4)
        for i in range(10):   # diez claves que juntas trabajaron lo que un nodo
            e["nodos"][f"m{i}"] = dict(e["nodos"]["h1"], p=nc.VENTANA // 10)
        salen = [nc.otro_revisor(f"r{i}", "f", [], "h0", set(e["nodos"]), e, 1, D) for i in range(2000)]
        self.assertTrue(0.2 < sum(k[0] == "m" for k in salen) / 2000 < 0.3)

    def decide(self, votos, epoca=1, ya=()):
        cola = [k for k in "abcdef" if k not in ya]
        return nc.decidir([{"clave_publica": k, **({"resultado": "RECHAZADA", "leve": True} if r == "leve" else {"resultado": r})}
                           for k, r in votos.items()], list(ya), epoca, 1,
                          lambda y: next((k for k in cola if k not in y), None))

    def test_una_basta_y_solo_se_repite_si_no_hay_acuerdo(self):
        self.assertEqual(self.decide({}), ("pendiente", ["a"], []))
        self.assertEqual(self.decide({"a": "ACEPTADA"})[:2], ("valida", ["a"]))
        self.assertEqual(self.decide({"a": "RECHAZADA"})[:2], ("pendiente", ["a", "b"]))
        self.assertEqual(self.decide({"a": "RECHAZADA", "b": "RECHAZADA"}), ("mala", ["a", "b"], ["a", "b"]))
        self.assertEqual(self.decide({"a": "RECHAZADA", "b": "ACEPTADA"})[:2], ("pendiente", ["a", "b", "c"]))
        self.assertEqual(self.decide({"a": "RECHAZADA", "b": "ACEPTADA", "c": "ACEPTADA"})[0], "valida")
        self.assertEqual(self.decide({"a": "DISPUTA"})[:2], ("pendiente", ["a", "b"]))

    def test_un_rechazo_leve_de_otra_clase_llama_a_otro_y_una_aceptacion_basta(self):
        A, Z = "ACEPTADA", "RECHAZADA"
        self.assertEqual(self.decide({"a": "leve"})[:2], ("pendiente", ["a", "b"]))   # opinó: se llama a otro en el momento
        self.assertEqual(self.decide({"a": "leve", "b": A}), ("valida", ["a", "b"], []))
        self.assertEqual(self.decide({"a": "leve", "e": A})[0], "pendiente")          # la aceptación de un no sorteado no lo anula
        self.assertEqual(self.decide({"a": "leve", "b": "leve"})[:2], ("pendiente", ["a", "b", "c"]))   # solo leves: nunca "mala"
        self.assertEqual(self.decide({"a": "leve", "b": "leve", "c": A, "d": A})[0], "valida")
        self.assertEqual(self.decide({"a": "leve", "b": Z})[0], "mala")
        self.assertEqual(self.decide({"a": "leve", "b": "leve", "c": A}, ya=("a", "b", "c"))[0], "pendiente")
        self.assertEqual(self.decide({"a": "leve", "b": Z, "c": A}, ya=("a", "b", "c"))[0], "pendiente")

    def test_con_muchas_malas_hacen_falta_dos_aceptaciones_mas(self):
        d = lambda *si: nc.decidir([{"clave_publica": k, "resultado": "ACEPTADA"} for k in si], list("ab"), 1, 1, lambda y: None,
                                   lambda k: True, 2)[0]
        self.assertEqual((d("a"), d("a", "b")), ("pendiente", "valida"))

    def test_quien_no_fue_sorteado_no_decide(self):
        self.assertEqual(self.decide({"e": "ACEPTADA", "f": "ACEPTADA"}), ("pendiente", ["a"], []))

    def test_si_no_responde_se_suma_otro(self):
        self.assertEqual(self.decide({}, 1 + nc.TURNO, ["a"])[1], ["a", "b"])

    def test_a_un_apagado_no_se_le_espera(self):
        cola = lambda y: next((k for k in "abcdef" if k not in y), None)
        d = lambda votos, *apagados: nc.decidir([{"clave_publica": k, "resultado": "ACEPTADA"} for k in votos], ["a"], 1, 1, cola,
                                                lambda k: k in apagados)
        self.assertEqual(d("")[:2], ("pendiente", ["a"]))
        self.assertEqual(d("", "a")[:2], ("pendiente", ["a", "b"]))
        self.assertEqual(d("b", "a")[:2], ("valida", ["a", "b"]))
        self.assertEqual(d("", "a", "b")[:2], ("pendiente", ["a", "b", "c"]))

    def test_con_un_encendido_sin_contestar_hacen_falta_dos(self):
        self.assertEqual(self.decide({"b": "ACEPTADA"}, 1, ["a", "b"])[0], "pendiente")
        self.assertEqual(self.decide({"b": "ACEPTADA", "c": "ACEPTADA"}, 1, ["a", "b", "c"])[0], "valida")
        self.assertEqual(self.decide({"a": "ACEPTADA", "b": "ACEPTADA"}, 1, ["a", "b"])[0], "valida")


class Epocas(unittest.TestCase):
    def pasar(self, e, autores, votos, epoca, lotes=frozenset(), misma=None, apagados=frozenset()):
        nodos = {k: {"prestado": False} for k in e["nodos"]}
        datos = {r: (k, [{"clave_publica": q, "resultado": v} for q, v in votos.get(r, {}).items()], set(nodos),
                     set(votos.get(r, {})) if misma is None else misma) for r, k in autores.items()}
        return nc.liquidar(datos, {k for k in nodos if k != "h0"}, e, nodos, epoca, f"f{epoca}", D, lotes, trabajaron=set(nodos) - apagados)

    def test_la_tanda_espera_a_sus_elegidas_y_se_paga(self):
        aut = {f"r{i}": "h0" for i in range(24)}
        dec, rev, quien, e = self.pasar(encendida(red(5)), aut, {}, 2)
        self.assertEqual(set(dec.values()), {"pendiente"})
        self.assertEqual(set(quien), {r for r, x in rev.items() if x})
        self.assertLess(len(quien), 24)
        dec, _, _, e = self.pasar(e, aut, {r: {ks[0]: "ACEPTADA"} for r, ks in quien.items()}, 3)
        self.assertEqual(set(dec.values()), {"valida"})
        self.assertEqual((e["abiertas"], e["tandas"]), ({}, {}))

    def test_solo_se_sortea_entre_encendidos_y_si_uno_se_apaga_pasa_a_otro(self):
        aut = {f"r{i}": "h0" for i in range(24)}
        # h5 y h6 tienen revisiones en los registros, pero esta época no han hecho nada
        _, _, quien, e = self.pasar(encendida(red(7)), aut, {}, 2, apagados={"h5", "h6"})
        self.assertFalse({"h5", "h6"} & {k for ks in quien.values() for k in ks})
        se_apaga = min(quien.values())[0]
        suyas, no = {r for r, ks in quien.items() if ks == [se_apaga]}, {se_apaga, "h5", "h6"}
        self.assertTrue(suyas)
        _, _, luego, e = self.pasar(e, aut, {}, 3, apagados=no)
        for r in suyas:   # a la época siguiente ya la tiene otro que está encendido
            self.assertTrue(set(luego[r]) - no)
        dec, _, _, _ = self.pasar(e, aut, {r: {next(k for k in ks if k not in no): "ACEPTADA"} for r, ks in luego.items()},
                                  4, apagados=no)
        self.assertEqual(set(dec.values()), {"valida"})

    def test_si_no_hay_nadie_encendido_no_se_reparte_a_todos(self):
        aut = {f"r{i}": "h0" for i in range(24)}
        _, _, quien, e = self.pasar(encendida(red(6)), aut, {}, 2, apagados={f"h{i}" for i in range(6)})
        self.assertEqual({len(ks) for ks in quien.values()}, {1})
        _, _, quien, _ = self.pasar(e, aut, {}, 3, apagados={f"h{i}" for i in range(5)})   # en cuanto vuelve uno, le toca a él
        self.assertTrue(all("h5" in ks for ks in quien.values()))

    def test_una_tanda_falsa_no_cobra_nada(self):
        aut, votos, e = {f"r{i}": "h0" for i in range(48)}, {}, encendida(red(6))
        malas = set()
        for ep in range(2, 40):
            dec, _, quien, e = self.pasar(e, aut, votos, ep)
            self.assertNotIn("valida", dec.values())
            for r, d in dec.items():
                if d != "pendiente":
                    malas.add(d); aut.pop(r)
            for r, ks in quien.items():
                for k in ks:
                    votos.setdefault(r, {})[k] = "RECHAZADA"
            if not aut:
                break
        self.assertEqual((aut, malas), ({}, {"falta"}))
        self.assertFalse(nc.de_confianza(e["nodos"]["h0"]))

    def test_sin_dos_de_su_clase_no_hay_multa_y_los_lotes_no_cuentan(self):
        votos = {"r": {f"h{i}": "RECHAZADA" for i in range(1, 6)}}
        dec, _, _, e = self.pasar(red(6), {"r": "h0"}, votos, 2, misma=set())
        self.assertEqual(dec["r"], "anulada")
        self.assertEqual(e["nodos"]["h0"]["v"].count("0"), 1)
        dec, _, _, e = self.pasar(red(6), {"r": "h0"}, votos, 2, lotes=frozenset({"r"}))
        self.assertEqual((dec["r"], e["nodos"]["h0"]["v"].count("0")), ("anulada", 0))

    def test_si_vence_la_espera_se_paga_solo_si_alguien_contesto_una_elegida(self):
        aut = {f"r{i}": "h0" for i in range(48)}
        dec, rev, quien, e = self.pasar(encendida(red(5)), aut, {}, 2)
        self.assertGreater(len(quien), 1)
        dec, _, _, _ = self.pasar(e, aut, {}, 2 + nc.ESPERA_MAX)
        self.assertEqual(set(dec.values()), {"pendiente"})
        r = min(quien)
        dec, _, _, _ = self.pasar(e, aut, {r: {quien[r][0]: "ACEPTADA"}}, 2 + nc.ESPERA_MAX)
        self.assertEqual({q for q, d in dec.items() if d == "valida"}, {q for q, x in rev.items() if not x} | {r})

    def test_al_encenderla_se_paga_al_llegar_cada_vez_menos(self):
        aut, e = {f"r{i}": "h0" for i in range(400)}, dict(red(5), desde=2)
        pagadas = []
        for ep in range(2, 8):
            dec, rev, _, _ = self.pasar(e, aut, {}, ep)
            pagadas.append(sum(d == "valida" for d in dec.values()) / sum(not x for x in rev.values()))
            self.assertFalse([r for r, d in dec.items() if d == "valida" and rev[r]])
        for x, y in zip(pagadas, (1, .75, .5, .25, 0, 0)):
            self.assertAlmostEqual(x, y, delta=.08)

    def test_turnos_entre_duenos_y_detras_de_las_elegidas(self):
        e = encendida(red(6, nuevo={"prestado": True}, otro={"prestado": True}))
        aut = {**{f"a{i:03}": "nuevo" for i in range(200)}, **{f"b{i}": "otro" for i in range(4)}, **{f"c{i}": "h0" for i in range(24)}}
        _, rev, quien, _ = self.pasar(e, aut, {}, 2)
        self.assertEqual({r for r, x in rev.items() if x == 1} - set(quien), set())
        n = [sum(r[0] == c for r in quien) for c in "ab"]
        self.assertGreater(n[1], 1)
        self.assertLessEqual(n[0] - n[1], 1 if n[1] < 4 else 200)

    def test_con_pocos_libres_no_se_sortea(self):
        e = red(5)
        libre = lambda *ks: lambda k: k in ks
        f = lambda q, *ks: nc.otro_revisor("r", "f", [], "h0", set(e["nodos"]), e, 1, D, libre(*ks), q)
        self.assertIsNone(f(3, "h1"))
        self.assertIn(f(3, "h1", "h2"), ("h1", "h2"))
        for k in ("h2", "h3", "h4"):   # los que no contestan nada no cuentan
            e["nodos"][k]["h"] = 0
        self.assertEqual(f(3, "h1"), "h1")

    def un_solo_revisor(self, responde, hasta=90):
        """h0 es el autor y solo h1 puede revisar su modelo. responde(respuesta) -> resultado o None."""
        e, votos, abiertas, pagadas, total = red(5), {}, {}, set(), 0
        nodos = {k: {"prestado": False} for k in e["nodos"]}
        for ep in range(2, hasta):
            if ep < 30:
                abiertas.update({f"{ep}-{i}": "h0" for i in range(12)})
                total += 12
            datos = {r: (k, [{"clave_publica": "h1", "resultado": votos[r]}] if votos.get(r) else [], {"h0", "h1"}, {"h1"})
                     for r, k in abiertas.items()}
            dec, _, quien, e = nc.liquidar(datos, {"h1"}, e, nodos, ep, f"f{ep}", D)
            for r, ks in quien.items():
                votos[r] = responde(r)
            pagadas |= {r for r, d in dec.items() if d == "valida"}
            for r, d in dec.items():
                if d != "pendiente":
                    del abiertas[r]
        self.abiertas, self.estado = abiertas, e
        return pagadas, total, votos

    def test_un_solo_revisor_y_todo_falso_no_cobra(self):
        for no in ("RECHAZADA", "DISPUTA"):
            self.assertEqual(self.un_solo_revisor(lambda r: no)[0], set())

    def test_un_solo_revisor_y_unas_pocas_falsas(self):
        falsa = lambda r: r.endswith("-3")
        pagadas, total, _ = self.un_solo_revisor(lambda r: "RECHAZADA" if falsa(r) else "ACEPTADA")
        self.assertFalse([r for r in pagadas if falsa(r)])
        self.assertEqual(len(pagadas), total * 11 // 12)
        self.assertTrue(nc.de_confianza(self.estado["nodos"]["h0"]))

    def test_un_solo_revisor_y_todo_bueno_cobra_todo(self):
        pagadas, total, _ = self.un_solo_revisor(lambda r: "ACEPTADA")
        self.assertEqual(len(pagadas), total)

    def test_la_rechazada_caduca_y_la_que_nadie_contesto_no(self):
        pagadas, total, _ = self.un_solo_revisor(lambda r: "RECHAZADA", 28 + nc.CADUCA)
        self.assertEqual((len(pagadas), len(self.abiertas) > 0), (0, True))
        self.un_solo_revisor(lambda r: "RECHAZADA", 30 + nc.CADUCA)
        self.assertEqual((self.abiertas, self.estado["abiertas"], self.estado["tandas"]), ({}, {}, {}))
        self.assertTrue(nc.de_confianza(self.estado["nodos"]["h0"]))   # ni cuenta para la confianza
        pagadas, total, _ = self.un_solo_revisor(lambda r: None, 30 + nc.CADUCA)
        self.assertEqual((len(pagadas), len(self.abiertas)), (0, total))

    def cola(self, contestan, hasta=12, antes=(), nuevas=0, **kw):
        """h0 y los de antes son autores; contestan(clave, época) -> cuántas de las suyas contesta. -> (sin contestar por época, decisiones, época)."""
        e, votos, viva, cuando, sin = red(5), {}, {r: "h4" for r in antes}, {}, []
        nodos, arrastradas = {k: {"prestado": False} for k in e["nodos"]}, set(antes)
        for ep in range(2, hasta):
            viva.update({f"n{ep}-{i}": "h0" for i in range(nuevas)})
            datos = {r: (k, [{"clave_publica": q, "resultado": v} for q, v in votos.get(r, {}).items()], set(nodos), set())
                     for r, k in viva.items()}
            dec, rev, quien, e = nc.liquidar(datos, set(nodos), e, nodos, ep, f"f{ep}", D, arrastradas=arrastradas, trabajaron=set(nodos), **kw)
            self.assertEqual((set(dec), set(rev)), (set(datos), set(datos)))
            toca = {}
            for r, ks in sorted(quien.items()):
                for k in ks:
                    toca.setdefault(k, []).append(r)
            sin.append({k: len(rs) for k, rs in toca.items()})
            for k, rs in toca.items():
                for r in rs[:contestan(k, ep)]:
                    votos.setdefault(r, {})[k] = "ACEPTADA"
            for r, d in dec.items():
                if d != "pendiente":
                    cuando[r] = (d, ep)
                    del viva[r]
            arrastradas = set(viva)
        return sin, cuando, e

    def test_nadie_recibe_mas_de_las_que_contesta(self):
        sin, _, e = self.cola(lambda k, ep: 0 if k == "h1" else 30, antes=[f"v{i:03}" for i in range(400)], nuevas=200)
        self.assertTrue(all(n <= nc.HUECOS_MAX for x in sin for n in x.values()))
        self.assertIn(max(x.get("h1", 0) for x in sin), range(1, nc.HUECOS + nc.AL_EMPEZAR * 3 // 2 + 1))   # el que no contesta no acumula más
        self.assertGreater(max(sin[-1].values()), nc.HUECOS + nc.AL_EMPEZAR * 3 // 2)  # a los rápidos les tocan más cada vez
        self.assertEqual(e["nodos"]["h1"]["h"], 0)

    def test_lo_de_antes_no_retrasa_lo_nuevo_y_acaba_pagandose(self):
        antes = [f"v{i:03}" for i in range(60)]
        rapido = lambda k, ep: 30
        _, con, _ = self.cola(rapido, 40, antes, 12)
        _, solo, _ = self.cola(rapido, 40, (), 12)
        self.assertEqual({con[r][0] for r in antes}, {"valida"})
        espera = lambda c: [ep - int(r[1:].split("-")[0]) for r, (_, ep) in c.items() if r[0] == "n"]
        self.assertLessEqual(sum(espera(con)) / len(espera(con)), sum(espera(solo)) / len(espera(solo)) + 0.5)

    def test_lo_de_antes_espera_sin_caducar_y_no_multa(self):
        nodos = {k: {"prestado": False} for k in red(5)["nodos"]}
        votos = [{"clave_publica": f"h{i}", "resultado": "RECHAZADA"} for i in range(1, 5)]
        datos = {"v": ("h0", votos, set(nodos), set(nodos))}
        dec, _, _, e = nc.liquidar(datos, set(nodos), red(5), nodos, 2, "f", D, arrastradas={"v"})
        self.assertEqual((dec["v"], e["nodos"]["h0"]["v"]), ("pendiente", "1" * nc.VENTANA))   # como sin la regla: ni multa ni anulada
        e = red(5)
        for k in e["nodos"]:   # nadie revisa: ni se abre ni caduca
            e["nodos"][k]["r"] = 0
        for ep in range(2, 5 + nc.CADUCA):
            dec, rev, quien, e = nc.liquidar({"v": ("h0", [], set(nodos), set())}, set(), e, nodos, ep, "f", D, arrastradas={"v"})
        self.assertEqual((dec["v"], rev["v"], quien, e["abiertas"]), ("pendiente", 4, {}, {}))

    def test_lo_de_antes_se_paga_con_lo_que_bastaba_sin_la_regla(self):
        nodos = {k: {"prestado": False} for k in red(5)["nodos"]}
        votos = [{"clave_publica": "h1", "resultado": "ACEPTADA"}]
        datos = {r: ("h0", votos, set(), set()) for r in ("vieja", "nueva")}   # nadie más puede revisarlas
        dec, _, _, e = nc.liquidar(datos, set(nodos), red(5), nodos, 2, "f", D, arrastradas={"vieja"}, bastan={"vieja"})
        self.assertEqual((dec["vieja"], dec["nueva"], e["nodos"]["h0"]["v"]), ("valida", "pendiente", "1" * nc.VENTANA))
        # solo vale para las de antes: lo que entró con la regla se decide por sorteo, aunque ya venga arrastrado
        dec, _, _, _ = nc.liquidar({"nueva": datos["nueva"]}, set(nodos), e, nodos, 3, "g", D, arrastradas={"nueva"}, bastan={"nueva"})
        self.assertEqual(dec["nueva"], "pendiente")

    def test_un_empate_tambien_caduca(self):
        nodos = {k: {"prestado": False} for k in red(5)["nodos"]}
        votos = [{"clave_publica": "h1", "resultado": "RECHAZADA"}, {"clave_publica": "h2", "resultado": "ACEPTADA"}]
        e, visto = red(5), []
        for ep in range(2, 3 + nc.CADUCA):
            dec, _, _, e = nc.liquidar({"r": ("h0", votos, {"h1", "h2"}, {"h1", "h2"})}, {"h1", "h2"}, e, nodos, ep, "f", D)
            visto.append(dec["r"])
        self.assertEqual((set(visto[:-1]), visto[-1]), ({"pendiente"}, "anulada"))
        self.assertEqual((e["abiertas"], e["nodos"]["h0"]["v"]), ({}, "1" * nc.VENTANA))

    def test_vence_la_espera_con_un_error_y_se_pagan_las_demas(self):
        """Dos revisores posibles, pero uno no contesta nunca: la tanda pasa a revisarse entera."""
        e, votos = red(5), {}
        nodos = {k: {"prestado": False} for k in e["nodos"]}
        aut = {f"r{i}": "h0" for i in range(48)}
        mal, pagadas = None, set()
        for ep in range(2, 60):
            datos = {r: (k, [{"clave_publica": "h1", "resultado": votos[r]}] if r in votos else [], {"h0", "h1", "h2"}, set())
                     for r, k in aut.items()}
            dec, _, quien, e = nc.liquidar(datos, {"h1", "h2"}, e, nodos, ep, f"f{ep}", D)
            if ep == 2:
                self.assertLess(len(quien), 48)
            for r in sorted(r for r, ks in quien.items() if "h1" in ks):
                mal = mal or r
                votos[r] = "RECHAZADA" if r == mal else "ACEPTADA"
            pagadas |= {r for r, d in dec.items() if d == "valida"}
            for r, d in dec.items():
                if d != "pendiente":
                    del aut[r]
        self.assertEqual((set(aut), len(pagadas)), ({mal}, 47))

    def test_el_estado_pasa_por_json_y_no_se_modifica_el_anterior(self):
        aut = {f"r{i}": "h0" for i in range(24)}
        _, _, quien, e = self.pasar(red(5), aut, {}, 2)
        antes = json.dumps(e, sort_keys=True)
        votos = {r: {ks[0]: "ACEPTADA"} for r, ks in quien.items()}
        a = self.pasar(e, aut, votos, 3)
        self.assertEqual(json.dumps(e, sort_keys=True), antes)
        self.assertEqual(a, self.pasar(json.loads(antes), aut, votos, 3))


class EnLaLiquidacion(Base):
    def test_nodo_nuevo_se_revisa_y_paga_con_una(self):
        r = self.resp("prestado", 0)
        rid = self.rid(r)
        a = s.liquidar([r], [self.verif(k, r, "ACEPTADA") for k in "abc"], "f", self.nodos, MODELOS, epoca=1, confianza={"previo": None})
        self.assertEqual(a["cuenta"]["valida"], 1)
        sin = s.liquidar([r], [], "f", self.nodos, MODELOS, epoca=1, confianza={"previo": None})
        self.assertEqual((sin["cuenta"]["pendiente"], sin["resumen"]["credits"]), (1, {}))
        self.assertIn(rid, sin["confianza"]["abiertas"])

    def test_multas(self):
        """La elegida de un nodo de confianza, UNA_DE veces el pago; la de un nodo al que se revisa todo, 2."""
        for quien, veces in (("a", nc.UNA_DE), ("prestado", 2)):
            r = self.resp(quien, 0)
            vs = [self.verif(k, r, "RECHAZADA") for k in ("a", "b", "c", "prestado", "ocioso") if k != quien]
            out = s.liquidar([r], vs, "f", self.nodos, MODELOS, epoca=1, confianza={"previo": None})
            u = s.unidades(MODELOS["m"]["config"], 20, 10)
            self.assertEqual(out["resumen"]["fines"], {self.pub[quien]: veces * u})
            self.assertEqual(ne.resumen_u(out["detalle"], {}, [])[1], {self.pub[quien]: veces * u})

    def test_apagada_no_cambia_nada(self):
        out = s.liquidar([self.resp("a", 0)], [], "f", self.nodos, MODELOS)
        self.assertNotIn("confianza", out)
        self.assertNotIn("anulada", out["cuenta"])

    def test_no_va_con_min_clase(self):
        with self.assertRaises(ValueError):
            s.liquidar([], [], "f", self.nodos, MODELOS, min_clase=3, confianza={"previo": None})


class Nodo(unittest.TestCase):
    def nodo(self, d, sorteadas):
        filas = [{"tipo": "respuesta", "firma": "x", "clave_publica": "otro", "clase_hw": "c", "prompt": f"p{i}"} for i in range(5)]
        (d / "ajenos" / "par").mkdir(parents=True)
        (d / "ajenos" / "par" / "2026-12-24.jsonl").write_text("\n".join(json.dumps(f) for f in filas) + "\n")
        (d / "pendientes-red.json").write_text(json.dumps({"epoca": 1, "ids": [nn.sha(nn.canon(filas[3]))], **({"sorteadas": True} if sorteadas else {})}))
        n = nn.Nodo.__new__(nn.Nodo)
        n.nombre, n.dir, n.cfg, n.estado, n.vistas = "n", d, {"pares": {"par": "otro"}}, {}, []
        n.memoria_corta = n.sin_tiempo = lambda: False
        n.guardar_estado = lambda: None
        n.revisar = lambda fila, *a: n.vistas.append(fila["prompt"])
        return n

    def test_solo_las_sorteadas(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as t, mock.patch.object(nn, "publica", lambda k: "yo"):
            n = self.nodo(Path(t), True)
            self.assertTrue(n.con_sorteo())
            n.verificar_ajenas(None, [], 10**6, "v", "c", True)
            self.assertEqual(n.vistas, ["p3"])
        with tempfile.TemporaryDirectory() as t:
            self.assertFalse(self.nodo(Path(t), False).con_sorteo())

    def test_primero_lo_pagado_y_las_sorteadas_con_tope(self):
        """25 dic (PR 180): las pruebas pagadas van antes; lo sorteado que no cupo en el tope se hace antes de volver a los lotes."""
        from unittest import mock
        import time
        import test_primero_lo_pagado as tp
        with tempfile.TemporaryDirectory() as t:
            n, pasos = tp.nodo(), []
            n.dir, n.nombre, n.cfg = Path(t), "n", {"segundos_ciclo": 1000}
            (n.dir / "pendientes-red.json").write_text(json.dumps({"epoca": 1, "ids": [], "sorteadas": True}))
            n.ollama = mock.Mock()
            n.motor_nombre, n.motor_local, n.sin_memoria = None, False, None
            for f in ("usar_ollama_propio", "preparar_motor", "evolucionar_motor", "guardar_estado"):
                setattr(n, f, lambda *a: None)
            n.modelos_listos, n.votar_escaladas, n.es_lento = (lambda: []), (lambda *a: 0), (lambda clave: True)
            n.verificar_ajenas = lambda c, m, cuantas, ov, cl, solo_pendientes=False: pasos.append((cuantas, solo_pendientes, round(n.hasta - time.time()))) or 0
            n.generador = lambda: object()
            n.generar_propias = lambda *a, solo_pruebas=False: pasos.append(("pagadas" if solo_pruebas else "gen", round(n.hasta - time.time()))) or 0
            with mock.patch.object(nn, "cargar_clave", return_value=None), mock.patch.object(nn, "clase_hardware", return_value="c"):
                self.assertNotIn("error", n.ciclo())
        self.assertEqual(pasos, [("pagadas", 1000), (10**6, True, 250), (1, False, 250), ("gen", 1000), (10**6, True, 1000),
                                 ("gen", 1000), (10**6, True, 1000)])


if __name__ == "__main__":
    unittest.main()
