"""La auditoría del modelo partido cobra en la red definitiva (python3 -m unittest test_auditoria_pago)."""
import json, unittest
import nint_auditoria_partida as A
import nint_sorteo as s
from nint_nodo import firmar
import test_prestamo as tp
from test_prestamo import HORA, PESOS
from test_sorteo import MODELOS


class R:
    def __init__(self, b): self.b = b
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def read(self): return self.b


class Pago(tp.Prestamo):
    def test_red_paga_partido(self):
        si = lambda req, timeout=30: R(json.dumps({"network": "x", "pago_partido": True}).encode())
        no = lambda req, timeout=30: R(b'{"network": "x"}')
        def caido(req, timeout=30): raise OSError("sin red")
        self.assertTrue(A.red_paga_partido("https://b", si))
        self.assertFalse(A.red_paga_partido("https://b", no))
        self.assertFalse(A.red_paga_partido("https://b", caido))
        self.assertFalse(A.red_paga_partido(None, si))

    def fila(self):   # como la firma la auditoría con pago_partido (sin los campos que la época no mira)
        return firmar(self.k["a"], {"tipo": "respuesta", "partido": True, "clase_hw": A.CLASE_PARTIDO, "clave_publica": self.pub["a"],
                                    "modelo": "m", "hora": HORA, "pesos_sha256": PESOS, "prompt": "caso", "respuesta": "x",
                                    "tokens": ["a"] * 10, "p_tokens": 20, "motor_huella": "2" * 64})

    def test_fila_de_la_auditoria_se_paga_cuando_otro_grupo_la_comprueba(self):
        r, regs = self.fila(), [self.asig({"b": 12}), self.papel("b")]
        self.assertEqual(self.liq([r], regs)["resumen"]["credits"], {})                          # sin comprobar: nada
        out = self.liq([r], regs, [self.verif("c", r, "ACEPTADA", clase=A.CLASE_PARTIDO)])
        self.assertEqual(set(out["resumen"]["credits"]), {self.pub["a"], self.pub["b"]})


if __name__ == "__main__":
    unittest.main()
