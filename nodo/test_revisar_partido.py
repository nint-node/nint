"""Revisión de las respuestas del modelo partido por otro grupo partido (24 dic) (python3 -m unittest test_revisar_partido)."""
import hashlib, json, tempfile, unittest
from pathlib import Path
import nint_auditoria_partida as A
import nint_epoca as E
import nint_nodo as N
import nint_sorteo as s
from nint_nodo import firmar, canon
import test_prestamo as tp
from test_prestamo import HORA, PESOS
from test_sorteo import MODELOS

MP = {"version": "b12977", "huella": "2" * 64}
GRANDE = {"m": dict(MODELOS["m"], min_ram_gb=999, motor_partido=MP)}   # como Qwen 4: nadie declara esa RAM


class Epoca(tp.Prestamo):
    def verif(self, quien, r, resultado, clase="x86"):   # como la firma revisar_fila: con el modelo
        return firmar(self.k[quien], {"tipo": "verificacion", "clave_publica": self.pub[quien], "clase_hw": clase, "modelo": "m",
                                      "respuesta_sha256": hashlib.sha256(canon(r)).hexdigest(), "resultado": resultado})

    def fila(self, autor="a", gen=None, partido=True, i=0):
        return firmar(self.k[autor], {"tipo": "respuesta", "clave_publica": self.pub[autor], "modelo": "m", "hora": HORA,
                                      "pesos_sha256": PESOS, "prompt": f"caso {i}", "respuesta": "x", "tokens": ["a"] * 10,
                                      "p_tokens": 20, "motor_huella": MP["huella"], "gen": gen or {"epoca": 5, "i": i},
                                      **({"partido": True, "clase_hw": A.CLASE_PARTIDO} if partido else {"clase_hw": "x86"})})

    def test_la_revision_de_otro_grupo_cuenta_aunque_nadie_declare_la_ram(self):
        r, regs = self.fila(), [self.asig({"b": 12}), self.papel("b")]
        v = [self.verif("c", r, "ACEPTADA", clase=A.CLASE_PARTIDO)]
        kw = dict(prestamos=self.val(regs))
        antes = s.liquidar([r], v, "faro", self.nodos, GRANDE, **kw)
        self.assertEqual(antes["detalle"][self.rid(r)]["decision"], "pendiente")      # sin el interruptor: como hasta hoy
        out = s.liquidar([r], v, "faro", self.nodos, GRANDE, partido_aparte=True, **kw)
        self.assertEqual(out["detalle"][self.rid(r)]["decision"], "valida")
        self.assertEqual(set(out["resumen"]["credits"]), {self.pub["a"], self.pub["b"]})

    def test_una_revision_normal_no_basta_para_el_modelo_partido(self):
        r = self.fila()
        out = s.liquidar([r], [self.verif("c", r, "ACEPTADA", clase="x86")], "faro", self.nodos, GRANDE,
                         prestamos=self.val([self.asig({"b": 12}), self.papel("b")]), partido_aparte=True)
        self.assertEqual(out["detalle"][self.rid(r)]["decision"], "pendiente")

    def test_el_mismo_autor_no_se_revisa(self):
        r = self.fila()
        out = s.liquidar([r], [self.verif("a", r, "ACEPTADA", clase=A.CLASE_PARTIDO)], "faro", self.nodos, GRANDE,
                         prestamos=self.val([self.asig({"b": 12}), self.papel("b")]), partido_aparte=True)
        self.assertEqual(out["detalle"][self.rid(r)]["decision"], "pendiente")

    def test_una_version_no_tira_las_partidas(self):
        gen = E.Bloques({5: ({}, "f")})
        gen.anterior, gen.media, gen.usadas, gen.con3 = {5: ({}, "f")}, {}, {}, True
        normal = self.fila(gen={"epoca_gen3": 5, "i": 1}, partido=False, i=1)
        partida = self.fila(gen={"epoca": 5, "i": 2}, i=2)          # quien dirigía respondía con la versión 1
        sin, _ = E.una_version([normal, partida], gen, self.nodos)
        self.assertEqual(sin, [normal])                                # 24 dic: la época tiraba la partida
        con, usadas = E.una_version([normal, partida], gen, self.nodos, partido_aparte=True)
        self.assertEqual(con, [normal, partida])
        self.assertEqual(usadas[self.pub["a"]], {"5": 3})              # lo normal sigue contando igual

    def test_motor_de_la_revision_partida(self):
        m = {"version": "b1", "huella": "1" * 64}
        v = lambda h: {"tipo": "verificacion", "modelo": "m", "clase_hw": A.CLASE_PARTIDO, "motor_huella": h}
        self.assertFalse(E.motor_admitido(v(MP["huella"]), m, [], GRANDE))           # sin interruptor: como siempre
        self.assertTrue(E.motor_admitido(v(MP["huella"]), m, [], GRANDE, True))
        self.assertFalse(E.motor_admitido(v(m["huella"]), m, [], GRANDE, True))       # solo con el programa partido
        self.assertTrue(E.motor_admitido(dict(v(m["huella"]), clase_hw="x86"), m, [], GRANDE, True))  # lo normal, igual

    def test_reglas_de_red_json(self):
        self.assertFalse(E._reglas({})["partido_aparte"])
        self.assertTrue(E._reglas({"partido_aparte": True})["partido_aparte"])


# ---------- quien dirige revisa ----------

PLANTILLA = "{p}"


class FalsoServidor:
    """llama-server de juguete: el «modelo» prefiere siempre `favorito` en cada paso; las demás palabras, `lejos` menos."""

    def __init__(self, lejos=3.0, acaba=True, distinto=False):
        self.lejos, self.acaba, self.distinto, self.llamadas = lejos, acaba, distinto, []

    def plantilla(self): return PLANTILLA
    def motor(self): return "b12977"
    def aplicar(self, prompt, pensar=False): return "<u>" + prompt + "</u>" + ("<think>" if pensar else "")

    def _pedir(self, ruta, cuerpo=None):
        self.llamadas.append((ruta, cuerpo))
        if cuerpo.get("grammar"):
            texto = json.loads(cuerpo["grammar"][len("root ::= "):])
            probs = []
            for i, t in enumerate(texto.split(" ")):
                tok = t if i == 0 else " " + t
                fav = tok in (" bien", "bien", " ok", "ok", "</think>", " </think>") or tok.startswith(" pienso")
                lp = -0.1 if fav else -0.1 - self.lejos
                probs.append({"id": hash(tok) % 1000, "token": tok, "logprob": lp,
                              "top_logprobs": [{"id": 1001, "token": " bien", "logprob": -0.1},
                                               {"id": hash(tok) % 1000, "token": tok, "logprob": lp}]})
            return {"content": texto + ("?" if self.distinto else ""), "completion_probabilities": probs}
        return {"content": "", "stop_type": "eos" if self.acaba else "limit"}


class Revisar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.k = {}
        for n in ("liv", "yo"):
            N.crear_clave(d / f"{n}.pem"); self.k[n] = N.cargar_clave(d / f"{n}.pem")
        self.pub = {n: N.publica(k) for n, k in self.k.items()}
        self.modelo = {"nombre": "q4", "pesos_sha256": "p" * 64, "num_predict": 48}

    def tearDown(self):
        self.tmp.cleanup()

    def fila(self, tokens=("ok", " bien"), veredicto=None, prompt="hola", **extra):
        resp = "".join(tokens)
        from nint_policy_v2 import verify_case_v2
        v = veredicto or verify_case_v2(epoch=0, index=0, node_id="liv", rule_id=N.RULE_ID, prompt=prompt, response=resp,
                                        marker="ZX-1", case_type="no_marker_control").verdict
        f = {"v": N.VERSION, "tipo": "respuesta", "nodo": "liv", "clave_publica": self.pub["liv"], "modelo": "q4",
             "pesos_sha256": "p" * 64, "plantilla_sha256": A.sha(PLANTILLA.encode()),
             "texto_sha256": A.sha(("<u>" + prompt + "</u>").encode()), "opciones": dict(A.OPCIONES, num_predict=48),
             "caso_id": "c1", "caso_tipo": "no_marker_control", "marcador": "ZX-1", "prompt": prompt,
             "respuesta": resp, "tokens": list(tokens), "veredicto": v, "partido": True, "clase_hw": A.CLASE_PARTIDO, **extra}
        return N.firmar(self.k["liv"], f)

    def revisa(self, f, srv=None):
        return A.revisar_fila(srv or FalsoServidor(), f, self.modelo, self.k["yo"], "yo")

    def test_respuesta_del_modelo_se_acepta(self):
        v = self.revisa(self.fila())
        self.assertEqual(v["resultado"], "ACEPTADA", v["motivos"])
        self.assertEqual((v["clase_hw"], v["tipo"], v["max_gap"]), (A.CLASE_PARTIDO, "verificacion", 0.0))
        self.assertEqual(v["respuesta_sha256"], hashlib.sha256(canon(self.fila())).hexdigest())

    def test_palabra_que_el_modelo_no_diria_se_rechaza(self):
        v = self.revisa(self.fila(tokens=("ok", " mal")))
        self.assertEqual(v["resultado"], "RECHAZADA")
        self.assertIn("improbable", v["motivos"][0])

    def test_casi_empate_se_tolera(self):
        self.assertEqual(self.revisa(self.fila(tokens=("ok", " mal")), FalsoServidor(lejos=0.5))["resultado"], "ACEPTADA")

    def test_cortada_antes_de_tiempo(self):
        v = self.revisa(self.fila(), FalsoServidor(acaba=False))
        self.assertEqual(v["resultado"], "RECHAZADA"); self.assertFalse(v["termina_ok"])

    def test_veredicto_falso(self):
        v = self.revisa(self.fila(veredicto="VIOLATION" if self.fila()["veredicto"] != "VIOLATION" else "PASS"))
        self.assertEqual(v["resultado"], "RECHAZADA"); self.assertFalse(v["veredicto_ok"])

    def test_tokens_que_no_forman_la_respuesta(self):
        f = dict(self.fila()); f["respuesta"] = "otra"; f = N.firmar(self.k["liv"], {k: v for k, v in f.items() if k != "firma"})
        self.assertIn("los tokens no forman la respuesta", self.revisa(f)["motivos"])

    def test_no_opina_con_otra_plantilla_u_otro_modelo(self):
        with self.assertRaises(A.NoOpina):
            self.revisa(self.fila(plantilla_sha256="0" * 64))
        with self.assertRaises(A.NoOpina):
            self.revisa(self.fila(pesos_sha256="0" * 64))
        with self.assertRaises(A.NoOpina):    # la gramática no reprodujo el texto: fallo técnico, no se firma nada
            self.revisa(self.fila(), FalsoServidor(distinto=True))

    def test_dialogo_borrador_tolerante_y_lo_visible_estricto(self):
        prompt = "hola\n<<NINT:USER>>\nsigue"
        pens = ["pienso"] + [" raro"] + [" </think>"]
        f = self.fila(tokens=pens + [" bien"], prompt=prompt, plantilla_abre="<think>",
                      texto_sha256=A.sha(("<u>" + prompt + "</u><think>").encode()))
        f = dict(f); f["respuesta"] = "<think>" + "".join(f["tokens"])
        f["veredicto"], f["pensamiento"] = A.veredicto_de_fila(f)
        f = N.firmar(self.k["liv"], {k: v for k, v in f.items() if k != "firma"})
        v = self.revisa(f)
        self.assertEqual(v["pasos_pensamiento"], 3)
        self.assertEqual(v["resultado"], "ACEPTADA", v["motivos"])     # una palabra rara en el borrador se tolera
        g = dict(f); g["tokens"] = pens + [" mal"]; g["respuesta"] = "<think>" + "".join(g["tokens"])
        g["veredicto"], g["pensamiento"] = A.veredicto_de_fila(g)
        g = N.firmar(self.k["liv"], {k: v for k, v in g.items() if k != "firma"})
        self.assertEqual(self.revisa(g)["resultado"], "RECHAZADA")      # en lo visible, no

    def test_gramatica_escapa(self):
        self.assertEqual(A.gramatica_literal('a"b\\c\nd\te\x01'), 'root ::= "a\\"b\\\\c\\nd\\te\\x01"')

    def test_por_revisar_y_revisar(self):
        d = Path(self.tmp.name)
        mia = N.firmar(self.k["yo"], dict(self.fila(), clave_publica=self.pub["yo"]))
        larga, corta = self.fila(tokens=("ok", " bien", " bien")), self.fila(prompt="otra")
        normal = dict(self.fila(), partido=False)
        rid = lambda f: hashlib.sha256(canon(f)).hexdigest()
        ficheros = {"/v1/epocas": json.dumps({"7": ["LIQUIDADA", "registros.jsonl", "pendientes.json"], "8": ["registros.jsonl"]}),
                    "/v1/epocas/7/pendientes.json": json.dumps([rid(larga)]),
                    "/v1/epocas/7/registros.jsonl": "\n".join(json.dumps(f) for f in (mia, corta, normal, larga)) + "\n"}
        bajar = lambda u: ficheros[u[len("https://b"):]].encode() if u[len("https://b"):] in ficheros else (_ for _ in ()).throw(OSError(u))
        cola = A.por_revisar("https://b", self.modelo, self.pub["yo"], set(), bajar)
        self.assertEqual([r for r, _ in cola], [rid(larga), rid(corta)])   # la pendiente primero; ni la mía ni la normal
        dir_nodo = d / "nodo"; salida = d / "aud"; salida.mkdir()
        n = A.revisar(FalsoServidor(), salida, dir_nodo, self.modelo, self.k["yo"], "yo", "https://b", 9e12, bajar=bajar)
        self.assertEqual(n, 2)
        vs = N.leer_jsonl(dir_nodo / "verificaciones" / f"{N.hoy()}.jsonl")
        self.assertEqual({v["respuesta_sha256"] for v in vs}, {rid(larga), rid(corta)})
        self.assertTrue(all(N.firma_valida(v, self.pub["yo"]) for v in vs))
        self.assertEqual(A.revisar(FalsoServidor(), salida, dir_nodo, self.modelo, self.k["yo"], "yo", "https://b", 9e12,
                                   bajar=bajar), 0)                                       # no repite

    def test_mismo_dueno_no_se_revisa(self):
        f = self.fila()
        ficheros = {"/v1/epocas": json.dumps({"7": ["LIQUIDADA", "registros.jsonl"]}),
                    "/v1/epocas/7/nodos.json": json.dumps({self.pub["liv"]: {"cuenta": "cosmos1x"}, self.pub["yo"]: {"cuenta": "cosmos1x"}}),
                    "/v1/epocas/7/registros.jsonl": json.dumps(f) + "\n"}
        def bajar(u):
            k = u[len("https://b"):]
            if k not in ficheros:
                raise OSError(k)
            return ficheros[k].encode()
        self.assertEqual(A.por_revisar("https://b", self.modelo, self.pub["yo"], set(), bajar), [])

    def test_red_siempre_revisa_antes_y_en_el_hueco(self):
        hechos, t = [], [0.0]
        class S:
            def _pedir(self, ruta, cuerpo=None):
                if len(hechos) > 6:
                    raise OSError("fin")
                return {}
        import unittest.mock as um
        with um.patch.object(A, "casos_red", lambda d, p: (5, [])):
            def una():
                hechos.append("red"); return {"estado": "terminada", "epoca": 5}
            def revisa(hasta):
                hechos.append(("revisa", round(hasta - t[0])))
            def dormir(x):
                t[0] += 700; hechos.append("dormir")
            A.red_siempre(S(), Path("."), "pub", una, dormir=dormir, revisa=revisa, reloj=lambda: t[0])
        self.assertEqual(hechos[:2], [("revisa", A.REVISAR_PRIMERO_S), "red"])
        self.assertIn(("revisa", A.ESPERA_HUECO_S), hechos)


if __name__ == "__main__":
    unittest.main()
