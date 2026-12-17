"""Orden «proponer» de las apps (nint_app.crear_propuesta): cada tipo sale firmado y el buzón lo acepta."""
import json, tempfile, unittest
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import nint_app as A
import nint_buzon as B
import nint_tesoreria as te
from nint_nodo import publica

CHAIN = "nint-test"
CUENTA = "cosmos1r7thtz9lxke9v90kcxark2acptc50deav4cprh"


class Proponer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); d = Path(self.tmp.name)
        self.k = Ed25519PrivateKey.from_private_bytes(b"\x07" * 32)
        (d / "red.json").write_text(json.dumps({"network": "t", "chain_id": CHAIN, "nodes": {}}))
        (d / "nodos.json").write_text(json.dumps({publica(self.k): {}}))
        (d / "modelos.json").write_text(json.dumps({"modelos": []}))
        (d / "epocas").mkdir()
        self.b = B.Buzon({"red": str(d / "red.json"), "nodos": str(d / "nodos.json"), "modelos": str(d / "modelos.json"),
                          "datos": str(d / "datos"), "epocas": str(d / "epocas")})

    def tearDown(self):
        self.tmp.cleanup()

    def test_cada_tipo_firmado_y_aceptado(self):
        casos = [dict(tipo="pago", para=CUENTA, nint=12.5), dict(tipo="moneda", denom="ibc/ABC123"),
                 dict(tipo="app", version="0.8", huella="ab" * 32), dict(tipo="generador", version="ia-5", huella="cd" * 32)]
        for c in casos:
            f = A.crear_propuesta(self.k, CHAIN, motivo="para probar", **c)
            self.assertTrue(te.propuesta_valida(f, CHAIN), c)
            self.assertEqual(self.b.tesoreria(f), (200, {"estado": "guardado"}), c)
        self.assertEqual(A.crear_propuesta(self.k, CHAIN, "pago", "x", para=CUENTA, nint=12.5, ahora=1)["amount_unint"], 12_500_000)

    def test_otra_cadena_no_vale(self):
        f = A.crear_propuesta(self.k, "otra", "moneda", "x", denom="ibc/ABC123")
        self.assertEqual(self.b.tesoreria(f)[0], 400)

    def test_datos_que_faltan(self):
        for c in (dict(tipo="pago", para=CUENTA), dict(tipo="pago", para="hola", nint=1), dict(tipo="moneda"),
                  dict(tipo="app", version="1"), dict(tipo="app", version="1", huella="xyz"), dict(tipo="raro")):
            with self.assertRaises(ValueError, msg=c):
                A.crear_propuesta(self.k, CHAIN, motivo="m", **c)
        with self.assertRaises(ValueError):
            A.crear_propuesta(self.k, CHAIN, "moneda", "", denom="ibc/ABC123")
        with self.assertRaises(ValueError):
            A.crear_propuesta(self.k, CHAIN, "moneda", "x" * 281, denom="ibc/ABC123")


class Veto(Proponer):
    def veto(self, id_="p1", chain=CHAIN):
        return {"tipo": "voto_tesoreria", "id": id_, "node": publica(self.k), "yes": False, "veto": True,
                "sig": self.k.sign(te.mensaje_veto(chain, id_)).hex()}

    def test_veto_aceptado_y_separado_del_voto(self):
        self.assertEqual(self.b.tesoreria(self.veto())[0], 200)
        self.assertEqual(self.b.tesoreria(self.veto(chain="otra"))[0], 400)
        voto = {"tipo": "voto_tesoreria", "id": "p1", "node": publica(self.k), "yes": True,
                "sig": self.k.sign(te.mensaje_voto(CHAIN, "p1", True)).hex()}
        falso = dict(voto, veto=True)            # firma de voto presentada como veto
        self.assertFalse(te.voto_valido(falso, CHAIN))
        props, votos = te.para_la_epoca([voto, self.veto(), falso], CHAIN, [])
        self.assertEqual(sorted(bool(v.get("veto")) for v in votos), [False, True])
        # ya en una época: no se repite, pero el veto no tapa al voto ni al revés
        props, votos = te.para_la_epoca([voto, self.veto()], CHAIN, [{"treasury_votes": [dict(voto)]}])
        self.assertEqual([bool(v.get("veto")) for v in votos], [True])


if __name__ == "__main__":
    unittest.main()
