"""Pago del modelo partido sin caducidad: la parte se aparta en su época y se paga fija al comprobarse
(python3 -m unittest test_reserva_partido)."""
import unittest
import nint_epoca as E
import nint_emision as em

U = 2 * em.R          # 2 h_ref
EM = {"tope_1_nint": 1_000_000, "inicio_hora": 0, "tau_bps": 700}


def ep(hora, detalle, prev):
    pagos, multas, estado = E.pagos_emision(EM, hora, prev, detalle)
    return pagos, multas, estado, prev + [{"manifest": {"emision": {"estado": estado}}}]


normal = lambda autor, dec="valida": {"autor": autor, "u": U, "decision": dec, "completo": False}
partida = lambda dec, **k: {"autor": "A", "u": U, "decision": dec, "completo": True, "partido": True, **k}


class Reserva(unittest.TestCase):
    def test_se_aparta_en_su_epoca(self):
        solo, _, _, _ = ep(0, {"n": normal("N")}, [])
        _, _, est_solo, _ = ep(0, {"n": normal("N")}, [])
        con, _, est, _ = ep(0, {"n": normal("N"), "p": partida("pendiente")}, [])
        self.assertLess(con["N"], solo["N"])                         # los demás no cobran la parte de la pendiente
        self.assertNotIn("A", con)                                   # y quien la hizo todavía tampoco
        self.assertGreater(est["reservas"]["p"]["x"], 0)
        # no se crea NINT: lo apartado sale de la base de la época y de la bolsa de bonificación
        self.assertAlmostEqual(con["N"] + est["reservas"]["p"]["x"] + est["bonif"], solo["N"] + est_solo["bonif"], delta=2)

    def test_se_paga_fija_y_no_se_come_la_epoca_en_que_se_resuelve(self):
        _, _, est0, prev = ep(0, {"p": partida("pendiente", reparto={"B": 12, "A": 4}), "n": normal("N")}, [])
        x = est0["reservas"]["p"]["x"]
        _, _, est1, prev = ep(5, {"p": partida("pendiente")}, prev)  # sigue esperando: no se aparta otra vez
        self.assertEqual(est1["reservas"]["p"]["x"], x); self.assertEqual(list(est1["reservas"]), ["p"])
        referencia, _, _, _ = ep(9_000, {"n": normal("M")}, prev)
        pagos, _, est, _ = ep(9_000, {"p": partida("valida"), "n": normal("M")}, prev)
        self.assertEqual(pagos["M"], referencia["M"])                # la época que la resuelve paga igual a los demás
        self.assertEqual(pagos["A"] + pagos["B"], x)                 # el importe apartado, entero
        self.assertEqual(pagos["B"], x * 12 // 16)
        self.assertEqual(est["reservas"], {}); self.assertEqual(est["reservas_pagadas"], x)

    def test_rechazada_vuelve_a_la_bolsa_de_la_epoca(self):
        _, _, est0, prev = ep(0, {"p": partida("pendiente"), "n": normal("N")}, [])
        x = est0["reservas"]["p"]["x"]
        referencia, _, _, _ = ep(3, {"n": normal("M")}, prev)
        pagos, multas, est, _ = ep(3, {"p": partida("falta"), "n": normal("M")}, prev)
        self.assertNotIn("A", pagos); self.assertEqual(multas["A"], x)       # muestreo completo: X_c = r_e
        self.assertEqual(pagos["M"], referencia["M"] + x)
        self.assertNotIn("reservas_pagadas", est)

    def test_rechazada_sin_trabajo_va_a_excedentes(self):
        _, _, est0, prev = ep(0, {"p": partida("pendiente"), "n": normal("N")}, [])
        _, _, ref, _ = ep(3, {}, prev)
        _, _, est, _ = ep(3, {"p": partida("anulada")}, prev)
        self.assertEqual(est["exc"], ref["exc"] + est0["reservas"]["p"]["x"])

    def test_valida_en_su_epoca_se_paga_normal(self):
        a, _, est, _ = ep(0, {"p": partida("valida"), "n": normal("N")}, [])
        b, _, _, _ = ep(0, {"p": dict(normal("A")), "n": normal("N")}, [])
        self.assertEqual(a, b); self.assertNotIn("reservas", est)

    def test_escalada_paga_la_reserva_una_sola_vez(self):
        _, _, est0, prev = ep(0, {"p": partida("pendiente", reparto={"B": 12, "A": 4}), "n": normal("N")}, [])
        x = est0["reservas"]["p"]["x"]
        ref, _, _, _ = ep(7, {"n": normal("M")}, prev)
        for salida, espera in (("valid", "valida"), ("false", "falta"), ("annulled", "anulada"), ("pending", None)):
            esc = {"decisions": [{"receipt": "p", "producer": "A", "outcome": salida}],
                   "creditos": {"A": U} if salida == "valid" else {}, "faltas": [("A", U, True)] if salida == "false" else []}
            res = E.reservas_resueltas(est0, esc)
            self.assertEqual(res, {"p": espera} if espera else {})
            self.assertEqual(esc["creditos"], {}); self.assertEqual(esc["faltas"], [])          # sin doble crédito en U
            pagos, multas, est, _ = (lambda a: a)(E.pagos_emision(EM, 7, prev, {"n": normal("M")}, esc["creditos"],
                                                                  esc["faltas"], resueltas=res)) + (None,)
            if espera == "valida":
                self.assertEqual(pagos["A"] + pagos["B"], x); self.assertEqual(pagos["M"], ref["M"])
                self.assertEqual(est["reservas"], {})
            elif espera:
                self.assertEqual(pagos["M"], ref["M"] + x); self.assertNotIn("A", pagos)
                self.assertEqual("A" in multas, espera == "falta")
            else:
                self.assertEqual(pagos, ref); self.assertIn("p", est["reservas"])                 # sigue apartada

    def test_reserva_sin_la_respuesta_en_la_epoca(self):   # se resuelve por escalada y la respuesta ya no llega
        _, _, est0, prev = ep(0, {"p": partida("pendiente", reparto={"B": 12, "A": 4})}, [])
        pagos, _, est, _ = (lambda a: a + (None,))(E.pagos_emision(EM, 4, prev, {}, {}, [], resueltas={"p": "valida"}))
        self.assertEqual(sum(pagos.values()), est0["reservas"]["p"]["x"]); self.assertIn("B", pagos)

    def test_piloto_sin_reservas(self):
        _, _, est, _ = ep(0, {"n": normal("N"), "q": normal("Q", "pendiente")}, [])
        self.assertNotIn("reservas", est)


if __name__ == "__main__":
    unittest.main()
