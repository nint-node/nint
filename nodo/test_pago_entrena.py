"""Pago por entrenar al atacante entre nodos (python3 -m unittest test_pago_entrena)."""
import unittest
from pathlib import Path
import nint_pago_entrena as pe
from test_sorteo import Base, MODELOS

RED = "nint-definitiva"
A, L = "aa" * 32, "bb" * 32


class PagoEntrena(Base):
    def setUp(self):
        super().setUp()
        from nint_nodo import crear_clave, cargar_clave, publica
        p = Path(self.tmp.name) / "rsi.pem"; crear_clave(p)
        self.kred = cargar_clave(p)
        self.firmante = publica(self.kred)

    def reg(self, quien=("a", "b"), ronda=210, clave=None, red=RED):
        return pe.registro(clave or self.kred, red, ronda, A, L, [self.pub[q] for q in quien])

    def test_paga_por_paso(self):
        import nint_epoca as E
        r = pe.registro(self.kred, RED, 211, A, L, [self.pub["a"], self.pub["b"]], pasos=60)
        self.assertTrue(pe.valido(r, RED, self.firmante))
        self.assertEqual(pe.creditos([r], RED, self.nodos, self.firmante, 3), {self.pub["a"]: 180, self.pub["b"]: 180})
        self.assertEqual(pe.creditos([self.reg()], RED, self.nodos, self.firmante, 3), {self.pub["a"]: 3, self.pub["b"]: 3})
        from nint_nodo import firmar
        for malo in (0, -1, True, 1.5, pe.MAX_PASOS + 1):   # firmado bien, pero con pasos imposibles
            x = firmar(self.kred, {k: v for k, v in dict(r, pasos=malo).items() if k != "firma"})
            self.assertFalse(pe.valido(x, RED, self.firmante))
        self.assertEqual(E._pago_entrena({"pago_entrena": True, "entrena_firmante": "x"})["u"], pe.U_DEFECTO)

    def test_solo_vale_firmado_por_la_red(self):
        self.assertTrue(pe.valido(self.reg(), RED, self.firmante))
        self.assertFalse(pe.valido(self.reg(clave=self.k["a"]), RED, self.firmante))     # un nodo no se paga solo
        self.assertFalse(pe.valido(self.reg(red="otra"), RED, self.firmante))
        self.assertFalse(pe.valido(self.reg(quien=("a",)), RED, self.firmante))           # una ronda necesita ≥2
        r = self.reg(); r["nodos"].append(self.pub["c"])
        self.assertFalse(pe.valido(r, RED, self.firmante))                                # no se pueden añadir nodos
        self.assertFalse(pe.valido(self.reg(), RED, None))

    def test_creditos_una_vez_por_ronda_y_solo_nodos_conocidos(self):
        regs = [self.reg(), self.reg(quien=("a", "c"))]                                  # misma ronda dos veces
        cr = pe.creditos(regs, RED, self.nodos, self.firmante, 10)
        self.assertEqual(sum(cr.values()), 20)
        cr2 = pe.creditos([self.reg(), self.reg(ronda=211)], RED, self.nodos, self.firmante, 10)
        self.assertEqual(cr2[self.pub["a"]], 20)
        fuera = pe.creditos([self.reg()], RED, {self.pub["a"]: {}}, self.firmante, 10)
        self.assertEqual(fuera, {self.pub["a"]: 10})

    def test_epoca_paga_entrenar_solo_si_esta_encendido(self):
        import nint_epoca as E
        modelos = {"modelos": [MODELOS["m"]]}
        r = self.reg()
        _, _, sin = E.construir(RED, None, [r], self.nodos, modelos)
        _, _, con = E.construir(RED, None, [r], self.nodos, modelos, pago_entrena={"firmante": self.firmante, "u": 7})
        self.assertEqual(sin["resumen"]["credits"], {})
        self.assertEqual(con["resumen"]["credits"], {self.pub["a"]: 7, self.pub["b"]: 7})
        self.assertEqual(con["resumen"]["training"], {self.pub["a"]: 7, self.pub["b"]: 7})
        self.assertIn(E.sha(E.s.canon(r)), E.cerrados([r], con, {"pago_entrena": {"firmante": self.firmante}}))   # no se vuelve a pagar
        self.assertNotIn(E.sha(E.s.canon(r)), E.cerrados([r], sin))                      # apagado: nada cambia

    def test_epoca_con_emision(self):
        import nint_epoca as E
        em = {"tope_1_nint": 1_000_000, "inicio_hora": 0, "tau_bps": 700}
        _, _, con = E.construir(RED, None, [self.reg()], self.nodos, {"modelos": [MODELOS["m"]]}, emision=em, hora=0,
                                pago_entrena={"firmante": self.firmante, "u": 10})
        cr = con["resumen"]["credits"]
        self.assertEqual(set(cr), {self.pub["a"], self.pub["b"]})
        self.assertEqual(cr[self.pub["a"]], cr[self.pub["b"]])
        self.assertGreater(cr[self.pub["a"]], 0)

    def test_red_conf(self):
        import nint_epoca as E
        self.assertIsNone(E._pago_entrena({}))
        self.assertEqual(E._pago_entrena({"pago_entrena": True, "entrena_firmante": "x", "u_entrena": 5}), {"firmante": "x", "u": 5})


class BuzonEntrena(unittest.TestCase):
    """El buzón solo guarda el registro si la red paga entrenar y lo firmó su llave."""
    def test_buzon(self):
        import json, tempfile
        import nint_buzon as B
        from nint_nodo import crear_clave, cargar_clave, publica
        tmp = tempfile.TemporaryDirectory(); d = Path(tmp.name)
        ks = []
        for i in range(3):
            crear_clave(d / f"{i}.pem"); ks.append(cargar_clave(d / f"{i}.pem"))
        pubs = [publica(k) for k in ks]
        red = {"network": "t", "nodes": {}, "pago_entrena": True, "entrena_firmante": pubs[2]}
        (d / "red.json").write_text(json.dumps(red))
        (d / "modelos.json").write_text(json.dumps({"modelos": []}))
        (d / "nodos.json").write_text(json.dumps({pubs[0]: {}, pubs[1]: {}}))
        b = B.Buzon({"red": str(d / "red.json"), "nodos": str(d / "nodos.json"), "modelos": str(d / "modelos.json"),
                     "datos": str(d / "datos")})
        bueno = pe.registro(ks[2], "t", 5, A, L, pubs[:2])
        falso = pe.registro(ks[0], "t", 5, A, L, pubs[:2])
        _, out = b.registros((json.dumps(bueno) + "\n" + json.dumps(falso) + "\n").encode())
        self.assertEqual((out["guardados"], out["rechazados"]), (1, 1), out)
        (d / "red.json").write_text(json.dumps(dict(red, pago_entrena=False)))
        _, out = b.registros((json.dumps(pe.registro(ks[2], "t", 6, A, L, pubs[:2])) + "\n").encode())
        self.assertEqual(out["guardados"], 0, out)
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
