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
        self.assertGreater(est["reservas"]["p"], 0)
        # no se crea NINT: lo apartado sale de la base de la época y de la bolsa de bonificación
        self.assertAlmostEqual(con["N"] + est["reservas"]["p"] + est["bonif"], solo["N"] + est_solo["bonif"], delta=2)

    def test_se_paga_fija_y_no_se_come_la_epoca_en_que_se_resuelve(self):
        _, _, est0, prev = ep(0, {"p": partida("pendiente"), "n": normal("N")}, [])
        x = est0["reservas"]["p"]
        _, _, est1, prev = ep(5, {"p": partida("pendiente")}, prev)  # sigue esperando: no se aparta otra vez
        self.assertEqual(est1["reservas"], {"p": x})
        referencia, _, _, _ = ep(9_000, {"n": normal("M")}, prev)
        pagos, _, est, _ = ep(9_000, {"p": partida("valida", reparto={"B": 12, "A": 4}), "n": normal("M")}, prev)
        self.assertEqual(pagos["M"], referencia["M"])                # la época que la resuelve paga igual a los demás
        self.assertEqual(pagos["A"] + pagos["B"], x)                 # el importe apartado, entero
        self.assertEqual(pagos["B"], x * 12 // 16)
        self.assertEqual(est["reservas"], {}); self.assertEqual(est["reservas_pagadas"], x)

    def test_rechazada_vuelve_a_la_bolsa_de_la_epoca(self):
        _, _, est0, prev = ep(0, {"p": partida("pendiente"), "n": normal("N")}, [])
        x = est0["reservas"]["p"]
        referencia, _, _, _ = ep(3, {"n": normal("M")}, prev)
        pagos, multas, est, _ = ep(3, {"p": partida("falta"), "n": normal("M")}, prev)
        self.assertNotIn("A", pagos); self.assertEqual(multas["A"], x)       # muestreo completo: X_c = r_e
        self.assertEqual(pagos["M"], referencia["M"] + x)
        self.assertNotIn("reservas_pagadas", est)

    def test_rechazada_sin_trabajo_va_a_excedentes(self):
        _, _, est0, prev = ep(0, {"p": partida("pendiente"), "n": normal("N")}, [])
        _, _, ref, _ = ep(3, {}, prev)
        _, _, est, _ = ep(3, {"p": partida("anulada")}, prev)
        self.assertEqual(est["exc"], ref["exc"] + est0["reservas"]["p"])

    def test_valida_en_su_epoca_se_paga_normal(self):
        a, _, est, _ = ep(0, {"p": partida("valida"), "n": normal("N")}, [])
        b, _, _, _ = ep(0, {"p": dict(normal("A")), "n": normal("N")}, [])
        self.assertEqual(a, b); self.assertNotIn("reservas", est)

    def test_piloto_sin_reservas(self):
        _, _, est, _ = ep(0, {"n": normal("N"), "q": normal("Q", "pendiente")}, [])
        self.assertNotIn("reservas", est)


if __name__ == "__main__":
    unittest.main()
