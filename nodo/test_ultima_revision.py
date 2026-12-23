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

    def test_mismo_dia_cuentan_las_dos(self):
        r = self.resp("prestado", 0)
        a = self.verif_h("a", r, "ACEPTADA", "2026-12-23T00:00:00Z")
        b = self.verif_h("a", r, "RECHAZADA", "2026-12-23T00:00:00Z")
        self.assertEqual(len(s.ultimas([a, b])), 2)
        self.assertEqual(s.liquidar([r], [a, b], "faro", self.nodos, MODELOS, ultima_revision=True)["cuenta"]["falta"], 1)

    def test_hora_futura_o_mal_escrita_no_fija_el_voto(self):
        r = self.resp("prestado", 0)
        hoy = self.verif_h("a", r, "RECHAZADA", "2026-12-23T00:00:00Z")
        for mala in ("2099-01-01T00:00:00Z", "zzzz", 7):
            otra = self.verif_h("a", r, "ACEPTADA", mala)
            self.assertEqual(s.ultimas([hoy, otra], "2026-12-23T17:07:00Z"), [hoy])
        sola = self.verif_h("a", r, "ACEPTADA", "2099-01-01T00:00:00Z")
        self.assertEqual(s.ultimas([sola], "2026-12-23T17:07:00Z"), [sola])   # si es la única, cuenta

    def test_arrastrada_un_rechazo_suelto_no_multa(self):
        r = self.resp("prestado", 0)
        rid = self.rid(r)
        uno = [self.verif_h("a", r, "RECHAZADA", "2026-12-23T00:00:00Z")]
        self.assertEqual(s.liquidar([r], uno, "faro", self.nodos, MODELOS, {rid}, ultima_revision=True)["cuenta"]["pendiente"], 1)
        self.assertEqual(s.liquidar([r], uno, "faro", self.nodos, MODELOS, {rid})["cuenta"]["falta"], 1)        # apagado: como antes
        self.assertEqual(s.liquidar([r], uno, "faro", self.nodos, MODELOS, ultima_revision=True)["cuenta"]["falta"], 1)  # nueva: como antes
        dos = uno + [self.verif_h("c", r, "RECHAZADA", "2026-12-23T00:00:00Z")]
        self.assertEqual(s.liquidar([r], dos, "faro", self.nodos, MODELOS, {rid}, ultima_revision=True)["cuenta"]["falta"], 1)
        acepta = dos + [self.verif_h("b", r, "ACEPTADA", "2026-12-23T00:00:00Z", "arm")]
        self.assertEqual(s.liquidar([r], acepta, "faro", self.nodos, MODELOS, {rid}, ultima_revision=True)["cuenta"]["pendiente"], 1)

    def test_arrastrada_dos_claves_misma_cuenta_no_multan(self):
        r = self.resp("prestado", 0)
        rid = self.rid(r)
        dos = [self.verif_h("a", r, "RECHAZADA", "2026-12-23T00:00:00Z"), self.verif_h("c", r, "RECHAZADA", "2026-12-23T00:00:00Z")]
        duenos = {self.pub["a"]: "cuenta1", self.pub["c"]: "cuenta1"}
        out = s.liquidar([r], dos, "faro", self.nodos, MODELOS, {rid}, ultima_revision=True, duenos=duenos)
        self.assertEqual(out["cuenta"]["pendiente"], 1)

    def test_arrastrada_mayoria_de_su_clase(self):
        r = self.resp("prestado", 0)
        rid = self.rid(r)
        vs = [self.verif_h("a", r, "RECHAZADA", "2026-12-23T00:00:00Z"), self.verif_h("b", r, "ACEPTADA", "2026-12-23T00:00:00Z"),
              self.verif_h("c", r, "ACEPTADA", "2026-12-23T00:00:00Z")]
        self.assertEqual(s.liquidar([r], vs, "faro", self.nodos, MODELOS, {rid}, ultima_revision=True)["cuenta"]["valida"], 1)
        self.assertEqual(s.liquidar([r], vs[:2], "faro", self.nodos, MODELOS, {rid}, ultima_revision=True)["cuenta"]["pendiente"], 1)

    def test_medida_antes_que_ultimas(self):
        r = firmar(self.k["prestado"], {"tipo": "respuesta", "clave_publica": self.pub["prestado"], "modelo": "m", "clase_hw": "x86",
                                        "prompt": "d", "tokens": ["a"] * 10, "p_tokens": 20, "lote": {"id": "l"}, "turnos": [1]})
        buena = firmar(self.k["a"], {"tipo": "verificacion", "clave_publica": self.pub["a"], "clase_hw": "x86", "hora": "2026-12-22T00:00:00Z",
                                     "respuesta_sha256": self.rid(r), "resultado": "ACEPTADA", "medida_dialogos": s.MEDIDA_DIALOGOS})
        vieja = self.verif_h("a", r, "RECHAZADA", "2026-12-23T00:00:00Z")   # sin la medida: no cuenta ni borra la buena
        self.assertEqual(s.liquidar([r], [buena, vieja], "faro", self.nodos, MODELOS, ultima_revision=True)["cuenta"]["valida"], 1)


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



class LoteNoConocido(Base):
    """Un nodo con una lista de lotes vieja rechaza con «no es un caso del lote» filas que sí lo son: no puede opinar."""
    def verif_m(self, quien, r, resultado, motivos, hora="2026-12-23T10:00:00Z"):
        return firmar(self.k[quien], {"tipo": "verificacion", "clave_publica": self.pub[quien], "clase_hw": "x86", "hora": hora,
                                      "respuesta_sha256": hashlib.sha256(canon(r)).hexdigest(), "resultado": resultado,
                                      "motivos": motivos})

    def test_solo_ese_motivo_y_solo_en_lotes_comprobados(self):
        r = self.resp("prestado", 0)
        rid = frozenset([self.rid(r)])
        viejo = self.verif_m("a", r, "RECHAZADA", [s.NO_ES_DEL_LOTE])
        bueno = self.verif_m("b", r, "ACEPTADA", [])
        kw = dict(sin_multa=rid)
        self.assertEqual(s.liquidar([r], [viejo, bueno], "faro", self.nodos, MODELOS, **kw)["cuenta"]["valida"], 0)
        self.assertEqual(s.liquidar([r], [viejo, bueno], "faro", self.nodos, MODELOS, lote_comprobado=rid, **kw)["cuenta"]["valida"], 1)
        # sin nadie más, queda pendiente: quitar ese rechazo no la da por buena
        self.assertEqual(s.liquidar([r], [viejo], "faro", self.nodos, MODELOS, lote_comprobado=rid, **kw)["cuenta"]["valida"], 0)
        # otro motivo, o ese motivo junto a otro, sigue siendo un rechazo
        for motivos in (["tokens distintos"], [s.NO_ES_DEL_LOTE, "tokens distintos"]):
            otro = self.verif_m("a", r, "RECHAZADA", motivos)
            self.assertEqual(s.liquidar([r], [otro, bueno], "faro", self.nodos, MODELOS, lote_comprobado=rid, **kw)["cuenta"]["valida"], 0)
        # una fila que la época no comprobó como caso de lote no se beneficia
        self.assertEqual(s.liquidar([r], [viejo, bueno], "faro", self.nodos, MODELOS, lote_comprobado=frozenset(), **kw)["cuenta"]["valida"], 0)

    def test_no_borra_una_revision_buena_del_mismo_nodo(self):
        r = self.resp("prestado", 0)
        rid = frozenset([self.rid(r)])
        vs = [self.verif_m("a", r, "ACEPTADA", [], "2026-12-22T10:00:00Z"),
              self.verif_m("a", r, "RECHAZADA", [s.NO_ES_DEL_LOTE], "2026-12-23T10:00:00Z")]
        self.assertEqual(s.liquidar([r], vs, "faro", self.nodos, MODELOS, sin_multa=rid, lote_comprobado=rid,
                                    ultima_revision=True)["cuenta"]["valida"], 1)

if __name__ == "__main__":
    unittest.main()
