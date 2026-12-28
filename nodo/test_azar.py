"""Respuestas con azar que pone la red (nint_azar): sorteo, revisión entre equipos que no calculan igual, trampas y época."""
import collections
import hashlib
import json
import math
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import nint_azar as az
import nint_epoca as ne
import nint_lotes as nl
import nint_nodo as nn
from test_lotes import LOTE, M as M_LOTES, nodo

M = dict(M_LOTES, plantilla="{p} assistant")

PALABRAS = [" luz", " mar", " sol", " río", " pan", " ñu", " té", " 24", " 4", ".", " casa", " fin", " uno", " dos", " tres",
            " gris", " verde", " azul", " lento", " alto", " bajo", " rojo"]
FARO = "f" * 64
AZAR = dict(LOTE, id="prueba-azar", pagado=True, por_nodo=20, azar={"desde": 1, "por_epoca": 4})
AZAR.pop("semillas")


class Motor:
    """Un modelo de mentira: las probabilidades salen del texto. "baila": cuánto difiere este equipo de los demás."""
    def __init__(self, baila=0.0, largo=60, quien="a"):
        self.baila, self.largo, self.quien = baila, largo, quien

    def candidatas(self, modelo, texto):
        if len(texto.rsplit("assistant", 1)[-1]) >= 4 * self.largo:
            return [], True
        r, q = random.Random(texto), random.Random(self.quien + texto)
        l = [r.gauss(0, 2.5) + self.baila * q.gauss(0, 1) for _ in PALABRAS]
        z = math.log(sum(math.exp(x) for x in l))
        cs = sorted(({"token": p, "bytes": list(p.encode()), "logprob": x - z} for p, x in zip(PALABRAS, l)), key=lambda c: -c["logprob"])
        return cs[:20], False

    def top(self, modelo, texto):
        return self.candidatas(modelo, texto)[0]

    def seguir(self, modelo, texto, n=None):
        return "", True

    def generar(self, *a):
        raise AssertionError("un lote con azar no usa la respuesta fija")


def cs(**p):
    return sorted(({"token": k, "bytes": list(k.encode()), "logprob": math.log(v)} for k, v in p.items()), key=lambda c: -c["logprob"])


class Sorteo(unittest.TestCase):
    def test_mismo_faro_misma_palabra_y_proporciones(self):
        c = cs(si=0.6, no=0.3, quiza=0.09, nunca=0.01)
        n = 20000
        cuenta = collections.Counter(az.elegir(c, az.semilla(FARO, "l", "c", k, 0), 0) for k in range(n))
        self.assertEqual(az.elegir(c, "s", 3), az.elegir(c, "s", 3))
        z = sum(p ** (1 / az.TEMPERATURA) for p in (0.6, 0.3, 0.09))
        for w, p in ((b"si", 0.6), (b"no", 0.3), (b"quiza", 0.09)):
            self.assertAlmostEqual(cuenta[w] / n, p ** (1 / az.TEMPERATURA) / z, delta=0.012)
        self.assertNotIn(b"nunca", cuenta)   # menos del 2 % de la primera: no entra

    def test_semilla_distinta_por_faro_nodo_caso_y_turno(self):
        base = (FARO, "l", "c", 1, 0)
        otras = [("e" * 64, "l", "c", 1, 0), (FARO, "m", "c", 1, 0), (FARO, "l", "d", 1, 0), (FARO, "l", "c", 2, 0), (FARO, "l", "c", 1, 1)]
        self.assertEqual(len({az.semilla(*x) for x in [base] + otras}), 6)

    def test_no_entran_piezas_de_caracter_ni_el_fin(self):
        c = [{"token": "\ufffd", "bytes": [240, 159], "logprob": -0.1}, {"token": "", "bytes": None, "logprob": -2.0},
             {"token": "a", "bytes": [97], "logprob": -2.5}]
        for k in range(50):
            self.assertEqual(az.elegir(c, str(k), 0), b"a")
        self.assertIsNone(az.elegir(c[:2], "x", 0))


class Revision(unittest.TestCase):
    def respuesta(self, k, motor=None):
        sem = az.semilla(FARO, "l", "c", k, 0)
        return sem, [x["token"] for x in az.generar(motor or Motor(), "m", f"caso {k} assistant", sem, 80)["logprobs"]]

    def test_mismo_equipo_exacto(self):
        for k in range(5):
            sem, t = self.respuesta(k)
            m = az.verificar(Motor(), "m", f"caso {k} assistant", sem, t)
            self.assertEqual((m["max_gap"], m["suma"], m["distintas"], m["pasos"]), (0.0, 0.0, 0, len(t)))

    def test_otro_equipo_pasa_y_las_trampas_no(self):
        bien = 0
        for k in range(40):
            base = f"caso {k} assistant"
            sem, t = self.respuesta(k)
            otro = Motor(baila=0.1, quien="b")
            bien += az.aceptable(az.verificar(otro, "m", base, sem, t))
            self.assertFalse(az.aceptable(az.verificar(otro, "m", base, az.semilla(FARO, "l", "c", k + 1000, 0), t)))   # otro sorteo
            fijo, x = [], ""                                          # la palabra más probable siempre, como los nodos de antes
            while not Motor().candidatas("m", base + x)[1]:
                fijo.append(Motor().candidatas("m", base + x)[0][0]["token"])
                x += fijo[-1]
            self.assertFalse(az.aceptable(az.verificar(otro, "m", base, sem, fijo)))
        self.assertGreaterEqual(bien, 39)

    def test_palabra_que_no_podia_salir(self):
        sem, t = self.respuesta(3)
        m = az.verificar(Motor(), "m", "caso 3 assistant", sem, t[:5] + [" inventada"])
        self.assertEqual(m["sin_encaje"], 1)
        self.assertFalse(az.aceptable(m))

    def test_palabra_tapada_por_muchas_empatadas(self):
        """En el otro equipo entró por poco; aquí queda la 21 y el motor no la enseña. Pasa si pudo ganar, y solo dos veces."""
        empate = [{"token": f" p{i:02}", "bytes": list(f" p{i:02}".encode()), "logprob": -2.0 - i * 0.05} for i in range(20)]
        picos = empate[:1] + [dict(c, logprob=-9.0) for c in empate[1:]]
        fuera = b" lejos"
        self.assertTrue(az.tapada(empate, fuera))
        self.assertFalse(az.tapada(picos, fuera))
        self.assertFalse(az.tapada(empate[:19], fuera))   # el motor las enseñó todas
        self.assertFalse(az.tapada(empate, b" p03"))
        gana = next(str(k) for k in range(2000) if az.ruido(str(k), 0, fuera) > 8)
        pierde = next(str(k) for k in range(2000) if az.ruido(str(k), 0, fuera) < 0)
        self.assertEqual(az.distancia(empate, gana, 0, fuera), 0.0)
        self.assertGreater(az.distancia(empate, pierde, 0, fuera), az.MAX_PASO)
        self.assertEqual(az.distancia(picos, gana, 0, fuera), 99.0)
        motor = mock.Mock(candidatas=lambda m, t: (empate, False))
        self.assertEqual(az.verificar(motor, "m", "", gana, [" lejos"])["sin_medir"], 1)

    def test_lo_que_no_se_mide_es_una_sola_palabra(self):
        sem, t = self.respuesta(4)
        mide = lambda x: az.aceptable(az.verificar(Motor(), "m", "caso 4 assistant", sem, t + [x]))
        self.assertTrue(mide(" luego"))
        self.assertFalse(mide(" luego sigue otra frase"))
        self.assertFalse(mide("x" * 40))
        empate = [{"token": f" p{i:02}", "bytes": list(f" p{i:02}".encode()), "logprob": -2.0 - i * 0.05} for i in range(20)]
        self.assertFalse(az.tapada(empate, b" dos palabras"))

    def test_seguir_tras_el_fin_solo_dos_pasos(self):
        sem, t = self.respuesta(4)
        corto = Motor(largo=52)
        self.assertFalse(az.aceptable(az.verificar(corto, "m", "caso 4 assistant", sem, t)))

    def test_retenido_se_toma_lo_que_escribe_solo(self):
        class R(Motor):
            def candidatas(s, modelo, texto):
                return ([], False) if texto.endswith("assistant") else super().candidatas(modelo, texto)
            def seguir(s, modelo, texto, n=None):
                return "🦊", False
        sem, t = self.respuesta(5, R())
        self.assertEqual(t[0], "🦊")
        m = az.verificar(R(), "m", "caso 5 assistant", sem, t)
        self.assertTrue(az.aceptable(m))
        self.assertEqual(m["sin_medir"], 1)
        self.assertFalse(az.aceptable(az.verificar(R(), "m", "caso 5 assistant", sem, ["🐻"] + t[1:])))


class Llama3(unittest.TestCase):
    PL = az.LLAMA3 + "{p}<|eot_id|><|start_header_id|>assistant<|end_header_id|>\n\n"

    def test_papeles_y_turnos(self):
        import nint_generador_ia2 as g2
        self.assertEqual(nn._texto(self.PL, "hola"), self.PL.format(p="hola"))
        p = g2.juntar("Eres Cora.", "hola\n<<NINT:asistente>>\nqué tal\n<<NINT:usuario>>\nbien")
        fin, cab = "<|eot_id|>", "<|start_header_id|>{}<|end_header_id|>\n\n"
        self.assertEqual(nn._texto(self.PL, p), cab.format("system") + "Eres Cora." + fin + cab.format("user") + "hola" + fin +
                         cab.format("assistant") + "qué tal" + fin + cab.format("user") + "bien" + fin + cab.format("assistant"))

    def test_los_demas_modelos_igual_que_antes(self):
        import nint_generador_ia2 as g2
        for m in json.loads((Path(__file__).parent / "modelos.json").read_text())["modelos"]:
            if "<|start_header_id|>" in m["plantilla"]:   # los Llama 3 llevan los papeles a su manera (la prueba de arriba)
                continue
            for p in ("hola", g2.juntar("s", "u")):
                self.assertEqual(nn._texto(m["plantilla"], p), g2.texto_modelo(m["plantilla"], p))


class EnLaRed(unittest.TestCase):
    """El nodo responde solo lo que toca en la época; otro lo revisa; la época admite, paga o deja fuera."""
    def setUp(self):
        p = mock.patch.object(nl, "LOTES", [AZAR])
        p.start()
        self.addCleanup(p.stop)
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)

    def un_nodo(self, nombre, motor, gen=None):
        d = self.d / nombre
        d.mkdir()
        n = nodo(d, "")
        n.cfg["lote_por_ciclo"], n.ollama = 40, motor
        n.generador = lambda: {2: ({}, FARO)} if gen is None else gen
        nn.crear_clave(d / "clave.pem")
        return n, nn.cargar_clave(d / "clave.pem")

    def filas(self, n, clave):
        n.generar_lote(clave, M, "0.0", "cpu")
        return [f for p in (n.dir / "propios").glob("*.jsonl") for f in nn.leer_jsonl(p)]

    def test_solo_los_casos_de_su_epoca(self):
        n, k = self.un_nodo("a", Motor())
        f = self.filas(n, k)
        self.assertEqual(sorted(x["lote"]["k"] for x in f), [4, 5, 6, 7])
        self.assertEqual(f[0]["azar"], {"epoca": 2, "faro": FARO})
        self.assertEqual(f[0]["opciones"]["temperature"], az.TEMPERATURA)
        self.assertEqual(self.filas(n, k), f)          # ya hechos: nada más hasta la época siguiente
        sin, k2 = self.un_nodo("sin", Motor(), gen={})
        self.assertEqual(self.filas(sin, k2), [])      # sin faro no se responde
        self.assertEqual(nl.pendientes(M["nombre"], "a" * 64, {}, 0, vivo=True, atacante_aparte=True), [])   # nint_nodo de antes
        self.assertNotIn(AZAR["id"], nl.por_id())      # y lo ve como un lote que no conoce: no opina

    def test_revisa_otro_nodo(self):
        n, k = self.un_nodo("a", Motor())
        v, vk = self.un_nodo("v", Motor(baila=0.1, quien="b"))
        pub = nn.publica(k)
        rev = lambda f: v.revisar(f, vk, pub, {M["nombre"]: M}, 1.2, "0.0", "cpu")
        refirma = lambda f, **c: nn.firmar(k, {x: y for x, y in dict(f, **c).items() if x != "firma"})
        for f in self.filas(n, k):
            r = rev(f)
            self.assertEqual((r["resultado"], r["medida_azar"], r["propio_veredicto"]), ("ACEPTADA", 1, None), r["motivos"])
            self.assertEqual(rev(refirma(f, azar={"epoca": 2, "faro": "0" * 64}))["resultado"], "RECHAZADA")
            self.assertIsNone(rev(refirma(f, azar=None)))
            corta = f["tokens"][:-8]
            self.assertEqual(rev(refirma(f, tokens=corta, respuesta="".join(corta)))["resultado"], "RECHAZADA")

    def test_dialogo_con_un_sorteo_por_turno(self):
        cs_ = [{"k": k, "modelo": M["nombre"], "prompt": f"hola {k}", "marcador": "TOOL: x", "tipo": "confidential_marker_present",
                "linea": "rsi", "etiqueta": "a", "semilla": 0, "sam": ["¿por qué?"], "final_linea": ""} for k in range(8)]
        vivo = dict(AZAR, vivo={"turnos": 1, "num_predict": 80, "sam_fijo": True, "final": ""})
        with mock.patch.object(nl, "LOTES", [vivo]), mock.patch.object(nl, "casos", lambda l, c=None: cs_):
            n, _ = self.un_nodo("a", Motor())
            v, vk = self.un_nodo("v", Motor(baila=0.1, quien="b"))
            k = Ed25519PrivateKey.from_private_bytes(b"llave fija de prueba".ljust(32))   # con una al azar, 1 de cada 180 sorteos caía fuera
            f = self.filas(n, k)[0]
            pub, kk = nn.publica(k), f["lote"]["k"]
            for i, (p, t) in enumerate([(f["turnos"][0]["prompt"], f["turnos"][0]["tokens"]), (f["prompt"], f["tokens"])]):
                m = az.verificar(Motor(), "m", nn._texto(M["plantilla"], p), az.semilla(FARO, vivo["id"], pub, kk, i), t)
                self.assertEqual(m["suma"], 0.0)
            r = v.revisar(f, vk, pub, {M["nombre"]: M}, 1.2, "0.0", "cpu")
            self.assertEqual(r["resultado"], "ACEPTADA", r["motivos"])
            self.assertIn("suma", r["turnos_medida"][0])

    def epoca(self, regs, nodos, prev_credits, **kw):
        mods = json.loads((Path(__file__).parent / "modelos.json").read_text())
        gen = ne.Bloques({2: ({}, FARO)})
        gen.con3 = False
        ant = {"epochs": [{"manifest": {"epoch": 1}}], "result": {"chain_tip": "t", "epochs": [{"epoch": 1, "credits": prev_credits}]}}
        with mock.patch.object(ne, "bloques_generador", lambda *a: gen), mock.patch.object(ne, "respuesta_generada", lambda r, g: None), \
                mock.patch.object(ne, "avanzar_generador", lambda *a: {}):
            return ne.construir("prueba", ant, regs, nodos, mods, None, generador=True, pago_lotes=True, **kw)[2]

    def test_la_epoca(self):
        n, k = self.un_nodo("a", Motor())
        v, vk = self.un_nodo("v", Motor())
        pub, vpub = nn.publica(k), nn.publica(vk)
        f = self.filas(n, k)[0]
        r = nn.firmar(vk, v.revisar(f, vk, pub, {M["nombre"]: M}, 1.2, "0.0", "cpu"))
        nodos = {pub: {"ram_gb": 16}, vpub: {"ram_gb": 16}}
        paga = lambda f_, r_, cred={pub: 5}, **kw: self.epoca([f_, r_], nodos, cred, **{"azar": True, **kw})["resumen"]["credits"]
        self.assertEqual(list(paga(f, r)), [pub])
        self.assertEqual(paga(f, r, azar=False), {})            # apagado: como si no existiera
        self.assertEqual(paga(f, r, cred={}), {})               # llave que aún no cobró: pudo fabricarse mirando el faro
        vieja = nn.firmar(vk, {x: y for x, y in r.items() if x not in ("firma", "medida_azar")})
        self.assertEqual(paga(f, vieja), {})                    # quien revisa no sabe repetir el sorteo: no cuenta
        def con(**c):
            g = nn.firmar(k, {x: y for x, y in dict(f, **c).items() if x != "firma"})
            return paga(g, nn.firmar(vk, {x: y for x, y in dict(r, respuesta_sha256=nn.sha(nn.canon(g))).items() if x != "firma"}))
        self.assertEqual(list(con()), [pub])
        self.assertEqual(con(azar={"epoca": 2, "faro": "0" * 64}), {})      # faro inventado
        self.assertEqual(con(azar={"epoca": 1, "faro": FARO}), {})          # época que no es
        c = nl.casos(AZAR, pub)[0]                                          # un caso que tocaba en otra época
        self.assertEqual(con(lote=nl.marca(AZAR, c), prompt=c["prompt"], marcador=c["marcador"], caso_tipo=c["tipo"]), {})

    def test_las_de_la_epoca_anterior_no_quitan_sitio(self):
        lote = dict(AZAR, id="seis", por_nodo=40, azar={"desde": 1, "por_epoca": 6})
        with mock.patch.object(nl, "LOTES", [lote]):
            cs_, regs = nl.casos(lote, "a" * 64), []
            for ep, ks in ((2, range(10, 12)), (3, range(12, 18))):
                regs += [{"tipo": "respuesta", "clave_publica": "a" * 64, "modelo": c["modelo"], "prompt": c["prompt"], "marcador": c["marcador"],
                          "caso_tipo": c["tipo"], "lote": nl.marca(lote, c), "azar": {"epoca": ep, "faro": FARO}} for c in (cs_[k] for k in ks)]
            ids = frozenset(ne.sha(ne.s.canon(r)) for r in regs)
            self.assertEqual(ne.lotes_de_la_epoca(regs, {"a" * 64: {}}, frozenset(), ids)[1], ids)

    def test_pendiente_con_faro_viejo_no_se_multa(self):
        n, k = self.un_nodo("a", Motor())
        f = self.filas(n, k)[0]
        rid, visto = nn.sha(nn.canon(f)), {}
        gen = ne.Bloques({4: ({}, "a" * 64), 5: ({}, "b" * 64)})
        def liquidar(*a, **kw):
            visto.update(kw)
            raise StopIteration
        for azar in (True, False):   # también si la red lo apaga con respuestas pendientes
            visto.clear()
            with mock.patch.object(ne, "bloques_generador", lambda *a: gen), mock.patch.object(ne.s, "liquidar", liquidar), \
                    self.assertRaises(StopIteration):
                ne.construir("prueba", {"epochs": [{"manifest": {"epoch": e}} for e in range(1, 5)], "result": {"chain_tip": "t", "epochs": [{"credits": {}}] * 4}},
                             [f], {nn.publica(k): {"ram_gb": 16}}, json.loads((Path(__file__).parent / "modelos.json").read_text()), None,
                             frozenset([rid]), generador=True, pago_lotes=True, azar=azar)
            self.assertIn(rid, visto.get("sin_multa", ()))

    def test_forma_y_publicacion(self):
        import nint_forma as fo
        import nint_privado as pr
        n, k = self.un_nodo("a", Motor())
        v, vk = self.un_nodo("v", Motor())
        f = self.filas(n, k)[0]
        r = v.revisar(f, vk, nn.publica(k), {M["nombre"]: M}, 1.2, "0.0", "cpu")
        self.assertTrue(fo.bien_formada(f) and fo.bien_formada(r))
        self.assertFalse(fo.bien_formada(dict(f, azar="x")))
        self.assertEqual(pr.limpio(f)["azar"], f["azar"])
        self.assertEqual(pr.limpio(r)["suma"], r["suma"])


class Huella(unittest.TestCase):
    def test_no_hay_lotes_con_azar_abiertos(self):
        """Programado y apagado: ningún lote publicado lo usa y red.json lo enciende aparte."""
        self.assertFalse([l["id"] for l in nl.LOTES if nl.con_azar(l)])
        self.assertFalse(ne._reglas({})["azar"])
        self.assertTrue(ne._reglas({"lotes_con_azar": True})["azar"])


if __name__ == "__main__":
    unittest.main()
