"""25 dic: red.json "improbable_cruzado_no_opina": un rechazo de OTRA clase solo por «improbable» con distancia <= 2 no vota."""
import hashlib
import unittest
import nint_sorteo as s
from nint_nodo import firmar, canon
from test_sorteo import Base, MODELOS

IMP = "texto improbable para el modelo (distancia {})"


class Leve(unittest.TestCase):
    def test_reconoce(self):
        f = lambda *m: {"resultado": "RECHAZADA", "motivos": list(m)}
        self.assertTrue(s.improbable_leve(f(IMP.format(1.591))))
        self.assertTrue(s.improbable_leve(f("turno de auditado improbable para el modelo (distancia 2.0)")))
        self.assertFalse(s.improbable_leve(f(IMP.format(2.4313))))
        self.assertFalse(s.improbable_leve(f(IMP.format(99.0))))
        self.assertFalse(s.improbable_leve(f(IMP.format(1.5), "respuesta cortada antes de tiempo")))
        self.assertFalse(s.improbable_leve(f()))
        self.assertFalse(s.improbable_leve({"resultado": "DISPUTA", "motivos": [IMP.format(1.5)]}))


class ImprobableCruzado(Base):
    def setUp(self):
        super().setUp()
        from nint_nodo import crear_clave, cargar_clave, publica
        from pathlib import Path
        for n in ("d", "e"):
            p = Path(self.tmp.name) / f"{n}.pem"
            crear_clave(p)
            self.k[n] = cargar_clave(p)
            self.pub[n] = publica(self.k[n])
            self.nodos[self.pub[n]] = {"prestado": False}
    def v(self, quien, r, res, clase="x86", motivos=None):
        x = {"tipo": "verificacion", "clave_publica": self.pub[quien], "clase_hw": clase, "hora": "2026-12-25T00:00:00Z",
             "respuesta_sha256": hashlib.sha256(canon(r)).hexdigest(), "resultado": res}
        if motivos:
            x["motivos"] = motivos
        return firmar(self.k[quien], x)

    def liq(self, r, vs, **kw):
        return s.liquidar([r], vs, "faro", self.nodos, MODELOS, multa_dos_duenos=True, **kw)

    def test_otra_clase_leve_no_vota(self):
        r = self.resp("prestado", 0)
        vs = [self.v("b", r, "ACEPTADA", "arm"), self.v("c", r, "RECHAZADA", "arm2", [IMP.format(1.591)])]
        self.assertEqual(self.liq(r, vs)["cuenta"]["pendiente"], 1)                         # apagado: empate, pendiente
        self.assertEqual(self.liq(r, vs, improbable_cruzado=True)["cuenta"]["valida"], 1)  # encendido: se paga

    def test_lejos_o_misma_clase_siguen_contando(self):
        r = self.resp("prestado", 0)
        lejos = [self.v("b", r, "ACEPTADA", "arm"), self.v("c", r, "RECHAZADA", "arm2", [IMP.format(2.43)])]
        self.assertEqual(self.liq(r, lejos, improbable_cruzado=True)["cuenta"]["pendiente"], 1)
        suya = [self.v("a", r, "RECHAZADA", "x86", [IMP.format(1.2)]), self.v("c", r, "RECHAZADA", "x86", [IMP.format(1.3)])]
        self.assertEqual(self.liq(r, suya, improbable_cruzado=True)["cuenta"]["falta"], 1)   # dos dueños de su clase: multa

    def test_solo_rechazo_leve_sigue_pendiente(self):
        r = self.resp("prestado", 0)
        vs = [self.v("b", r, "RECHAZADA", "arm", [IMP.format(1.5)])]
        out = self.liq(r, vs, improbable_cruzado=True)
        self.assertEqual(out["cuenta"]["pendiente"], 1)   # sin ninguna aceptación no se paga
        self.assertEqual(out["resumen"]["fines"], {})

    def test_con_confianza_llama_a_otro_en_la_misma_epoca(self):
        import nint_confianza as nc
        r = self.resp("prestado", 0)
        rid = hashlib.sha256(canon(r)).hexdigest()
        previo = nc.estado_inicial(self.nodos)
        for x in previo["nodos"].values():
            x["r"] = 1
        def con(vs, **kw):
            return self.liq(r, vs, epoca=1, confianza={"previo": previo}, **kw)
        primero = con([], improbable_cruzado=True)["confianza"]["abiertas"][rid][2]
        self.assertEqual(len(primero), 1)
        q1 = next(n for n, k in self.pub.items() if k.startswith(primero[0]))
        leve = self.v(q1, r, "RECHAZADA", "arm", [IMP.format(1.5)])
        dos = con([leve], improbable_cruzado=True)["confianza"]["abiertas"][rid][2]
        self.assertEqual(len(dos), 2)
        q2 = next(n for n, k in self.pub.items() if k.startswith(dos[1]))
        vs = [leve, self.v(q2, r, "ACEPTADA", "arm2")]
        self.assertEqual(con(vs, improbable_cruzado=True)["cuenta"]["valida"], 1)
        self.assertEqual(con(vs)["cuenta"]["pendiente"], 1)   # sin la marca, empate: hace falta un tercero

    def test_apagado_igual(self):
        r = self.resp("prestado", 0)
        vs = [self.v("b", r, "ACEPTADA", "arm"), self.v("c", r, "RECHAZADA", "arm2", [IMP.format(1.591)])]
        self.assertEqual(self.liq(r, vs), self.liq(r, vs, improbable_cruzado=False))

    def test_por_duenos(self):
        r = self.resp("prestado", 0)
        a = lambda q, c: self.v(q, r, "ACEPTADA", c)
        l = lambda q, c: self.v(q, r, "RECHAZADA", c, [IMP.format(1.5)])
        uno_uno = [a("b", "arm"), l("c", "arm2")]
        self.assertEqual(self.liq(r, uno_uno, improbable_cruzado=True)["cuenta"]["valida"], 1)
        uno_dos = [a("b", "arm"), l("c", "arm2"), l("d", "arm3")]
        self.assertEqual(self.liq(r, uno_dos, improbable_cruzado=True)["cuenta"]["pendiente"], 1)   # 2 dueños miden lo mismo
        dos_dos = [a("b", "arm"), a("e", "arm4"), l("c", "arm2"), l("d", "arm3")]
        self.assertEqual(self.liq(r, dos_dos)["cuenta"]["pendiente"], 1)
        self.assertEqual(self.liq(r, dos_dos, improbable_cruzado=True)["cuenta"]["valida"], 1)

    def test_reglas_de_red(self):
        import nint_epoca as ne
        self.assertFalse(ne._reglas({})["improbable_cruzado"])
        self.assertTrue(ne._reglas({"improbable_cruzado_no_opina": True})["improbable_cruzado"])


if __name__ == "__main__":
    unittest.main()
