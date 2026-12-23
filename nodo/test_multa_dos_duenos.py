"""23 dic: con "multa_dos_duenos", una respuesta de la muestra (también nueva) solo se multa si la rechazan dos dueños distintos
de su clase y nadie la acepta; si no, decide la mayoría de su clase o sigue pendiente. Apagado: igual que antes."""
import hashlib, unittest
import nint_sorteo as s
from nint_nodo import firmar, canon
from test_sorteo import Base, MODELOS


class MultaDosDuenos(Base):
    def v(self, quien, r, res, clase="x86"):
        return firmar(self.k[quien], {"tipo": "verificacion", "clave_publica": self.pub[quien], "clase_hw": clase, "hora": "2026-12-23T00:00:00Z",
                                      "respuesta_sha256": hashlib.sha256(canon(r)).hexdigest(), "resultado": res})

    def liq(self, r, vs, **kw):
        return s.liquidar([r], vs, "faro", self.nodos, MODELOS, **kw)

    def test_apagado_igual(self):
        r = self.resp("prestado", 0)
        for vs in ([self.v("a", r, "RECHAZADA")], [self.v("a", r, "RECHAZADA"), self.v("b", r, "ACEPTADA")], [self.v("b", r, "DISPUTA", "arm")]):
            self.assertEqual(self.liq(r, vs), self.liq(r, vs, multa_dos_duenos=False))

    def test_un_rechazo_nuevo_ni_multa_ni_pago(self):
        r = self.resp("prestado", 0)
        out = self.liq(r, [self.v("a", r, "RECHAZADA")], multa_dos_duenos=True)
        self.assertEqual(out["cuenta"], {"valida": 0, "pendiente": 1, "falta": 0})
        self.assertEqual(out["resumen"]["fines"], {})
        self.assertEqual(out["resumen"]["credits"], {})
        self.assertEqual(self.liq(r, [self.v("a", r, "RECHAZADA")])["cuenta"]["falta"], 1)   # antes: multa

    def test_dos_duenos_de_su_clase_multan(self):
        r = self.resp("prestado", 0)
        self.assertEqual(self.liq(r, [self.v("a", r, "RECHAZADA"), self.v("c", r, "RECHAZADA")], multa_dos_duenos=True)["cuenta"]["falta"], 1)

    def test_dos_claves_misma_cuenta_no_multan(self):
        r = self.resp("prestado", 0)
        duenos = {self.pub["a"]: "cuenta1", self.pub["c"]: "cuenta1"}
        out = self.liq(r, [self.v("a", r, "RECHAZADA"), self.v("c", r, "RECHAZADA")], multa_dos_duenos=True, duenos=duenos)
        self.assertEqual(out["cuenta"]["pendiente"], 1)

    def test_una_aceptacion_frena_la_multa(self):
        r = self.resp("prestado", 0)
        vs = [self.v("a", r, "RECHAZADA"), self.v("c", r, "RECHAZADA"), self.v("b", r, "ACEPTADA", "arm")]
        self.assertEqual(self.liq(r, vs, multa_dos_duenos=True)["cuenta"]["pendiente"], 1)

    def test_mayoria_de_su_clase_paga(self):
        r = self.resp("prestado", 0)
        vs = [self.v("a", r, "RECHAZADA"), self.v("b", r, "ACEPTADA"), self.v("c", r, "ACEPTADA")]
        self.assertEqual(self.liq(r, vs, multa_dos_duenos=True)["cuenta"]["valida"], 1)

    def test_sin_rechazo_de_su_clase_igual_que_antes(self):
        r = self.resp("prestado", 0)
        for vs in ([self.v("a", r, "ACEPTADA")], [self.v("b", r, "RECHAZADA", "arm"), self.v("c", r, "ACEPTADA", "arm")], []):
            self.assertEqual(self.liq(r, vs, multa_dos_duenos=True)["cuenta"], self.liq(r, vs)["cuenta"])

    def test_con_ultima_revision_a_la_vez(self):
        r = self.resp("prestado", 0)
        out = self.liq(r, [self.v("a", r, "RECHAZADA")], multa_dos_duenos=True, ultima_revision=True, duenos={})
        self.assertEqual(out["cuenta"]["pendiente"], 1)

    def test_construir_con_las_dos_marcas(self):
        import nint_epoca as ne
        from test_sorteo import CFG
        r = self.resp("prestado", 0)
        regs = [r, self.v("a", r, "RECHAZADA")]
        mods = {"modelos": [{"nombre": "m", "config": CFG, "plantilla": "{p}"}]}
        _, _, liq = ne.construir("prueba", None, regs, self.nodos, mods, None, ultima_revision=True, multa_dos_duenos=True)
        self.assertEqual(liq["cuenta"]["pendiente"], 1)
        _, _, liq0 = ne.construir("prueba", None, regs, self.nodos, mods, None)
        self.assertEqual(liq0["cuenta"]["falta"], 1)
        self.assertTrue(ne._reglas({"multa_dos_duenos": True})["multa_dos_duenos"])
        self.assertFalse(ne._reglas({})["multa_dos_duenos"])


if __name__ == "__main__":
    unittest.main()
