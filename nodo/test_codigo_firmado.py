import json, tempfile, unittest
from pathlib import Path
import nint_codigo_firmado as F

class T(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.llave = self.d / "k" / "llave.pem"
        self.pub = F.crear_llave(self.llave)
        self.s = self.d / "SHA256SUMS"
        self.s.write_text("a"*64 + "  nint_nodo.py\n" + "b"*64 + "  modelos.json\n")

    def test_ok_y_vuelta_atras(self):
        F.firmar(self.s, self.llave, serie=100)
        est = self.d / "serie"
        r = F.sumas_firmadas(self.s.read_bytes(), (self.d/"SHA256SUMS.firma").read_bytes(), est, [self.pub])
        self.assertEqual(r["nint_nodo.py"], "a"*64)
        self.assertEqual(est.read_text(), "100")
        viejo = (self.d/"SHA256SUMS.firma").read_bytes()
        F.firmar(self.s, self.llave, serie=200)
        F.sumas_firmadas(self.s.read_bytes(), (self.d/"SHA256SUMS.firma").read_bytes(), est, [self.pub])
        with self.assertRaises(F.FirmaInvalida):
            F.sumas_firmadas(self.s.read_bytes(), viejo, est, [self.pub])

    def test_lista_cambiada(self):
        F.firmar(self.s, self.llave, serie=5)
        otra = self.s.read_bytes().replace(b"a"*64, b"c"*64)
        with self.assertRaises(F.FirmaInvalida):
            F.sumas_firmadas(otra, (self.d/"SHA256SUMS.firma").read_bytes(), None, [self.pub])

    def test_firma_falsa_con_hash_recalculado(self):
        import hashlib, base64
        otra = b"c"*64 + b"  nint_nodo.py\n"
        f = json.loads((F.firmar(self.s, self.llave, serie=5)).read_text())
        f["sumas_sha256"] = hashlib.sha256(otra).hexdigest()
        with self.assertRaises(F.FirmaInvalida):
            F.comprobar(otra, json.dumps(f).encode(), [self.pub])
        f["serie"] = 6
        with self.assertRaises(F.FirmaInvalida):
            F.comprobar(self.s.read_bytes(), json.dumps(f).encode(), [self.pub])

    def test_otra_llave(self):
        otra = self.d / "k2" / "l.pem"; F.crear_llave(otra)
        F.firmar(self.s, otra, serie=5)
        with self.assertRaises(F.FirmaInvalida):
            F.comprobar(self.s.read_bytes(), (self.d/"SHA256SUMS.firma").read_bytes(), [self.pub])

    def test_sin_llave_en_app(self):
        F.firmar(self.s, self.llave, serie=5)
        with self.assertRaises(F.FirmaInvalida):
            F.comprobar(self.s.read_bytes(), (self.d/"SHA256SUMS.firma").read_bytes(), ["__LLAVE_PUBLICA__"])

    def test_basura(self):
        with self.assertRaises(F.FirmaInvalida):
            F.comprobar(self.s.read_bytes(), b"<html>404</html>", [self.pub])

    def _tres(self):
        ks = []
        for i in range(3):
            r = self.d / f"m{i}" / "l.pem"; ks.append((r, F.crear_llave(r)))
        return ks

    def test_dos_de_tres(self):
        (a, pa), (b, pb), (c, pc) = self._tres()
        todas = [pa, pb, pc]
        firma = self.d / "SHA256SUMS.firma"
        F.firmar(self.s, a, serie=50)
        with self.assertRaises(F.FirmaInvalida):        # una sola firma no basta
            F.comprobar(self.s.read_bytes(), firma.read_bytes(), todas, 2)
        F.firmar(self.s, a)                             # la misma persona otra vez no cuenta doble
        with self.assertRaises(F.FirmaInvalida):
            F.comprobar(self.s.read_bytes(), firma.read_bytes(), todas, 2)
        F.firmar(self.s, c)                             # segunda persona: completa, misma serie
        self.assertEqual(F.comprobar(self.s.read_bytes(), firma.read_bytes(), todas, 2), 50)
        st = F.estado_firmas(self.s.read_bytes(), firma.read_bytes(), todas, 2)
        self.assertTrue(st["ok"]); self.assertEqual(st["faltan"], 0); self.assertEqual(set(st["firmadas"]), {pa, pc})

    def test_firma_de_llave_ajena_no_cuenta(self):
        (a, pa), (b, pb), _ = self._tres()
        fuera = self.d / "fuera" / "l.pem"; F.crear_llave(fuera)
        F.firmar(self.s, a, serie=7); F.firmar(self.s, fuera)
        with self.assertRaises(F.FirmaInvalida):
            F.comprobar(self.s.read_bytes(), (self.d / "SHA256SUMS.firma").read_bytes(), [pa, pb], 2)

    def test_firma_copiada_bajo_otra_llave_no_cuenta(self):
        import base64
        (a, pa), (b, pb), _ = self._tres()
        f = json.loads(F.firmar(self.s, a, serie=9).read_text())
        f["firmas"].append({"llave": pb, "firma": f["firmas"][0]["firma"]})
        with self.assertRaises(F.FirmaInvalida):
            F.comprobar(self.s.read_bytes(), json.dumps(f).encode(), [pa, pb], 2)

    def test_lista_nueva_empieza_de_cero(self):
        (a, pa), (b, pb), _ = self._tres()
        F.firmar(self.s, a, serie=10)
        self.s.write_text("d"*64 + "  nint_nodo.py\n")
        F.firmar(self.s, b, serie=11)                   # otra lista: la firma vieja de A no se arrastra
        f = json.loads((self.d / "SHA256SUMS.firma").read_text())
        self.assertEqual([x["llave"] for x in f["firmas"]], [pb])
        with self.assertRaises(F.FirmaInvalida):
            F.comprobar(self.s.read_bytes(), json.dumps(f).encode(), [pa, pb], 2)

    def test_verificador_viejo_sigue_aceptando(self):
        """Las apps con el verificador de una sola llave leen solo "firma": debe ser la de la llave histórica."""
        (a, pa), (b, pb), _ = self._tres()
        vieja = F.LLAVE_HISTORICA
        try:
            F.LLAVE_HISTORICA = pa
            F.firmar(self.s, b, serie=20); F.firmar(self.s, a)
        finally:
            F.LLAVE_HISTORICA = vieja
        f = json.loads((self.d / "SHA256SUMS.firma").read_text())
        solo = {k: f[k] for k in ("formato", "serie", "fecha", "sumas_sha256", "firma")}
        self.assertEqual(F.comprobar(self.s.read_bytes(), json.dumps(solo).encode(), [pa], 1), 20)

    def test_fichero_de_formato_viejo_vale(self):
        import base64, hashlib
        from cryptography.hazmat.primitives import serialization
        k = serialization.load_pem_private_key(self.llave.read_bytes(), password=None)
        h = hashlib.sha256(self.s.read_bytes()).hexdigest()
        f = {"formato": F.FORMATO, "serie": 3, "sumas_sha256": h, "firma": base64.b64encode(k.sign(F.mensaje(3, h))).decode()}
        self.assertEqual(F.comprobar(self.s.read_bytes(), json.dumps(f).encode(), [self.pub]), 3)

unittest.main()
