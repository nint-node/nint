"""24 dic: con "clase_sin_version", «misma clase» (reglas v0.4.2) no mira la versión del motor. Apagado: igual que antes."""
import hashlib, unittest
import nint_sorteo as s
from nint_nodo import firmar, canon
from test_sorteo import Base, MODELOS


class ClaseSinVersion(Base):
    def r(self, clase):
        return firmar(self.k["prestado"], {"tipo": "respuesta", "clave_publica": self.pub["prestado"], "modelo": "m", "clase_hw": clase,
                                           "prompt": "c", "tokens": ["a"] * 10, "p_tokens": 20})

    def v(self, quien, r, res, clase):
        return firmar(self.k[quien], {"tipo": "verificacion", "clave_publica": self.pub[quien], "clase_hw": clase,
                                      "respuesta_sha256": hashlib.sha256(canon(r)).hexdigest(), "resultado": res})

    def test_nombres(self):
        f = s.clase_sin_version_de
        self.assertEqual(f("linux-x86_64-cpu-ollama0.40.19"), "linux-x86_64-cpu-ollama")
        self.assertEqual(f("linux-x86_64-cpu-ollama"), "linux-x86_64-cpu-ollama")
        self.assertEqual(f("darwin-x86_64-cpu-llamacpp-b12977"), "darwin-x86_64-cpu-llamacpp")
        self.assertEqual(f("darwin-arm64-metal-ollama0.40.21"), f("darwin-arm64-metal-ollama"))
        self.assertNotEqual(f("darwin-arm64-metal-ollama"), f("linux-x86_64-cpu-ollama"))
        self.assertNotEqual(f("windows-amd64-cpu-ollama0.40.21"), f("windows-amd64-vulkan-ollama0.40.21"))
        self.assertEqual(f("partido"), "partido")
        self.assertEqual(f(None), "")

    def test_otra_version_acepta_y_paga(self):
        r = self.r("linux-x86_64-cpu-ollama0.40.21")
        vs = [self.v("a", r, "ACEPTADA", "linux-x86_64-cpu-ollama0.40.19"), self.v("b", r, "DISPUTA", "windows-amd64-cpu-ollama0.40.21")]
        self.assertEqual(s.liquidar([r], vs, "f", self.nodos, MODELOS)["cuenta"]["pendiente"], 1)
        self.assertEqual(s.liquidar([r], vs, "f", self.nodos, MODELOS, clase_sin_version=True, multa_dos_duenos=True)["cuenta"]["valida"], 1)

    def test_simetrico_rechazo_de_otra_version(self):
        r = self.r("darwin-arm64-metal-ollama0.40.21")
        vs = [self.v("a", r, "RECHAZADA", "darwin-arm64-metal-ollama")]
        self.assertEqual(s.liquidar([r], vs, "f", self.nodos, MODELOS)["cuenta"]["pendiente"], 1)
        out = s.liquidar([r], vs, "f", self.nodos, MODELOS, clase_sin_version=True, multa_dos_duenos=True)
        self.assertEqual(out["cuenta"]["pendiente"], 1)   # con la regla de dos dueños, un rechazo solo no multa
        dos = vs + [self.v("c", r, "RECHAZADA", "darwin-arm64-metal-ollama0.40.19")]
        self.assertEqual(s.liquidar([r], dos, "f", self.nodos, MODELOS, clase_sin_version=True, multa_dos_duenos=True)["cuenta"]["falta"], 1)

    def test_sin_multa_dos_duenos_no_tiene_efecto(self):
        r = self.r("darwin-arm64-metal-ollama0.40.21")
        vs = [self.v("a", r, "RECHAZADA", "darwin-arm64-metal-ollama")]
        self.assertEqual(s.liquidar([r], vs, "f", self.nodos, MODELOS, clase_sin_version=True),
                         s.liquidar([r], vs, "f", self.nodos, MODELOS))
        self.assertEqual(s.liquidar([r], vs, "f", self.nodos, MODELOS, clase_sin_version=True)["cuenta"]["pendiente"], 1)

    def test_apagado_igual(self):
        r = self.r("linux-x86_64-cpu-ollama0.40.21")
        vs = [self.v("a", r, "ACEPTADA", "linux-x86_64-cpu-ollama0.40.19")]
        self.assertEqual(s.liquidar([r], vs, "f", self.nodos, MODELOS), s.liquidar([r], vs, "f", self.nodos, MODELOS, clase_sin_version=False))

    def test_construir_y_reglas(self):
        import nint_epoca as ne
        from test_sorteo import CFG
        r = self.r("linux-x86_64-cpu-ollama0.40.21")
        regs = [r, self.v("a", r, "RECHAZADA", "linux-x86_64-cpu-ollama")]
        mods = {"modelos": [{"nombre": "m", "config": CFG, "plantilla": "{p}"}]}
        regs.append(self.v("c", r, "RECHAZADA", "linux-x86_64-cpu-ollama0.40.19"))
        self.assertEqual(ne.construir("prueba", None, regs, self.nodos, mods, None, clase_sin_version=True, multa_dos_duenos=True)[2]["cuenta"]["falta"], 1)
        self.assertEqual(ne.construir("prueba", None, regs, self.nodos, mods, None, clase_sin_version=True)[2]["cuenta"]["pendiente"], 1)
        self.assertEqual(ne.construir("prueba", None, regs, self.nodos, mods, None)[2]["cuenta"]["pendiente"], 1)
        self.assertTrue(ne._reglas({"clase_sin_version": True})["clase_sin_version"])
        self.assertFalse(ne._reglas({})["clase_sin_version"])


if __name__ == "__main__":
    unittest.main()
