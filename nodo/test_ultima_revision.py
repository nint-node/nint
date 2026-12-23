"""23 dic: con "ultima_revision" cuenta solo la última revisión de cada nodo (un rechazo viejo, p. ej. del comprobador
con distancia 99, deja de bloquear si el mismo nodo la acepta después), y el nodo revisa primero las pendientes."""
import hashlib, json, tempfile, unittest
from pathlib import Path
from unittest import mock

import nint_sorteo as s
from nint_nodo import firmar, canon
from test_sorteo import Base, MODELOS


class UltimaRevision(Base):
    def verif_h(self, quien, r, resultado, hora, clase="x86"):
        return firmar(self.k[quien], {"tipo": "verificacion", "clave_publica": self.pub[quien], "clase_hw": clase, "hora": hora,
                                      "respuesta_sha256": hashlib.sha256(canon(r)).hexdigest(), "resultado": resultado})

    def test_rechazo_viejo_cede_ante_aceptacion_nueva(self):
        r = self.resp("prestado", 0)
        vs = [self.verif_h("a", r, "RECHAZADA", "2026-12-19T10:00:00Z"), self.verif_h("a", r, "ACEPTADA", "2026-12-23T10:00:00Z")]
        sin = s.liquidar([r], vs, "faro", self.nodos, MODELOS)
        con = s.liquidar([r], vs, "faro", self.nodos, MODELOS, ultima_revision=True)
        self.assertEqual(sin["cuenta"]["falta"], 1)          # antes: el rechazo viejo de la misma clase multaba
        self.assertEqual(con["cuenta"]["valida"], 1)

    def test_simetrico_aceptacion_vieja_cede_ante_rechazo_nuevo(self):
        r = self.resp("prestado", 0)
        vs = [self.verif_h("a", r, "ACEPTADA", "2026-12-19T10:00:00Z"), self.verif_h("a", r, "RECHAZADA", "2026-12-23T10:00:00Z")]
        con = s.liquidar([r], vs, "faro", self.nodos, MODELOS, ultima_revision=True)
        self.assertEqual(con["cuenta"]["falta"], 1)

    def test_otra_clase_mayoria_con_ultimas(self):
        r = self.resp("prestado", 0)
        vs = [self.verif_h("a", r, "RECHAZADA", "2026-12-19T10:00:00Z", "arm"), self.verif_h("a", r, "ACEPTADA", "2026-12-23T10:00:00Z", "arm")]
        self.assertEqual(s.liquidar([r], vs, "faro", self.nodos, MODELOS)["cuenta"]["pendiente"], 1)
        self.assertEqual(s.liquidar([r], vs, "faro", self.nodos, MODELOS, ultima_revision=True)["cuenta"]["valida"], 1)

    def test_apagado_igual_que_antes(self):
        rs = [self.resp("prestado", i) for i in range(3)]
        vs = [self.verif("a", rs[0], "ACEPTADA"), self.verif("b", rs[1], "DISPUTA", clase="arm")]
        self.assertEqual(s.liquidar(rs, vs, "faro", self.nodos, MODELOS),
                         s.liquidar(rs, vs, "faro", self.nodos, MODELOS, ultima_revision=False))

    def test_ultimas_determinista(self):
        r = self.resp("prestado", 0)
        a = self.verif_h("a", r, "ACEPTADA", "2026-12-23T10:00:00Z")
        b = self.verif_h("a", r, "RECHAZADA", "2026-12-23T10:00:00Z")   # misma hora: gana la de huella mayor
        self.assertEqual(s.ultimas([a, b]), s.ultimas([b, a]))


class PrioridadPendientes(unittest.TestCase):
    def test_pendientes_primero_y_una_revision_mas(self):
        import nint_nodo as nn
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            filas = [{"tipo": "respuesta", "firma": "x", "clave_publica": "otro", "clase_hw": "c", "prompt": f"p{i}", "i": i}
                     for i in range(5)]
            (d / "ajenos" / "par").mkdir(parents=True)
            (d / "ajenos" / "par" / "2026-12-19.jsonl").write_text("\n".join(json.dumps(f) for f in filas) + "\n")
            pend = [nn.sha(nn.canon(filas[3]))]
            (d / "pendientes-red.json").write_text(json.dumps({"epoca": 1, "ids": pend}))
            n = nn.Nodo.__new__(nn.Nodo)
            n.dir, n.cfg = d, {"pares": {"par": "otro"}}
            n.estado = {"verificadas": [nn.sha(nn.canon(f)) for f in filas]}   # ya revisadas todas una vez
            n.memoria_corta = lambda: False
            n.sin_tiempo = lambda: False
            n.guardar_estado = lambda: None
            n.registrar = lambda m: None
            vistas = []

            def revisar(fila, *a):
                vistas.append(fila["i"])
                return {"tipo": "verificacion"}
            n.revisar = revisar
            with mock.patch.object(nn, "anexar"), mock.patch.object(nn, "firmar", side_effect=lambda k, x: x), \
                    mock.patch.object(nn, "publica", return_value="yo"):
                self.assertEqual(n.verificar_ajenas(None, [], 10, "v", "c"), 1)
                self.assertEqual(vistas, [3])                       # solo la pendiente, otra vez
                self.assertEqual(n.verificar_ajenas(None, [], 10, "v", "c"), 0)   # y solo una vez


if __name__ == "__main__":
    unittest.main()
