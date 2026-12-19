import json, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "operacion" / "red-definitiva"))
import nint_emision as em
import tesoreria_directa as td


class T(unittest.TestCase):
    def test_quita_deuda_y_politica(self):
        pol = {"treasury_bps": 700, "bridge_debt_unint": 70_000_000_000}
        e = {"chain_id": "nint-1", "altura": 5, "almacenes": {"nint": [
            ["07", json.dumps(pol).encode().hex()], ["09", (69_800_000_000).to_bytes(8, "big").hex()], ["0a", "01"]],
            "bank": [["01", "02"]]}}
        n, deuda = td.quitar_deuda(e)
        self.assertEqual(deuda, 69_800_000_000)
        claves = [k for k, _ in n["almacenes"]["nint"]]
        self.assertEqual(claves, ["07", "0a"])
        self.assertEqual(json.loads(bytes.fromhex(n["almacenes"]["nint"][0][1]))["bridge_debt_unint"], 0)
        self.assertEqual(n["almacenes"]["bank"], e["almacenes"]["bank"])

    def test_emision_se_acaba_en_el_tramo_47(self):
        tope1 = 1_000_000 * 10**6
        e = em.estado_inicial(tope1, 0)
        total = 0
        while e["k"] <= 50:
            total += e["tope"]
            e = em.avanzar(e, em.fin_del_tramo(e) + 1)
        self.assertLessEqual(total, 10_000_000 * 10**6 - 70_000 * 10**6)
        self.assertGreater(total, 9_920_000 * 10**6)
        self.assertEqual(e["tope"], 0)

    def test_tramos_tempranos_sin_cambio(self):
        e = em.estado_inicial(1_000_000 * 10**6, 0)
        e2 = em.avanzar(e, em.fin_del_tramo(e) + 1)
        self.assertEqual(e2["tope"], 900_000 * 10**6)


if __name__ == "__main__":
    unittest.main()
