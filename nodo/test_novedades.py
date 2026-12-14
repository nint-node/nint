"""Pruebas de nint_novedades.py («Revisar los cambios antes de actualizar» y NOVEDADES.json firmado)."""
import datetime as dt
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import nint_novedades as N

UTC = dt.timezone.utc


def t(dia, hora=12):
    return dt.datetime(2026, 12, dia, hora, tzinfo=UTC)


def firma(d: dt.datetime) -> str:
    s = int(d.timestamp())
    return json.dumps({"formato": "nint-codigo-1", "serie": s, "fecha": N._iso(d), "sumas_sha256": "0" * 64, "firma": ""})


def novedades(*entradas) -> str:
    return json.dumps({"formato": N.FORMATO, "entradas": list(entradas)})


def entrada(dia, es="Cambio", seguridad=False, **kw):
    return dict(dict(fecha=N._iso(t(dia)), es=es, en="Change", enlace="https://github.com/nint-node/nint/pull/45",
                     seguridad=seguridad), **kw)


class Nodo:
    """Carpeta de datos y de código de un nodo de prueba."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.datos = Path(self.tmp.name) / "datos"; self.codigo = Path(self.tmp.name) / "codigo"
        self.datos.mkdir(); self.codigo.mkdir()
        (self.codigo / "SHA256SUMS").write_text("x")
        (self.codigo / "SHA256SUMS.firma").write_text(firma(t(1)))

    def publicar(self, dia_firma, *entradas):
        p = self.datos / N.PENDIENTE; p.mkdir(exist_ok=True)
        (p / "SHA256SUMS").write_text("y")
        (p / "SHA256SUMS.firma").write_text(firma(t(dia_firma, 13)))
        (p / N.NOMBRE).write_text(novedades(*entradas))


class TestNovedades(unittest.TestCase):
    def test_leer_ignora_lo_raro(self):
        ents = N.leer(novedades(entrada(3), {"fecha": "ayer", "es": "x", "en": "y"}, entrada(2, enlace="https://malo.com/x")))
        self.assertEqual([e["fecha"][:10] for e in ents], ["2026-12-02", "2026-12-03"])
        self.assertEqual(ents[0]["enlace"], N.ENLACE_GENERICO)        # enlace fuera del repo: el genérico
        self.assertEqual(N.leer(b"no es json"), [])

    def test_modo_automatico_instala(self):
        n = Nodo(); n.publicar(5, entrada(5))
        self.assertEqual(N.decidir(n.datos, n.codigo, ahora=t(30)), 0)    # sin «revisar» nunca hay pausa

    def test_revisar_espera_y_vence_a_los_14_dias(self):
        n = Nodo(); n.publicar(5, entrada(5)); N.poner_revisar(n.datos, True)
        self.assertEqual(N.decidir(n.datos, n.codigo, ahora=t(6)), 1)
        e = N.estado(n.datos, n.codigo, "es", ahora=t(6))
        self.assertTrue(e["pendiente"]); self.assertEqual(e["limite"], N._iso(t(19)))
        self.assertIn("Cambio", e["texto"]); self.assertTrue(e["enlace"].startswith("https://github.com/nint-node/nint/"))
        self.assertEqual(N.decidir(n.datos, n.codigo, ahora=t(19, 11)), 1)
        self.assertEqual(N.decidir(n.datos, n.codigo, ahora=t(19, 13)), 2)
        N.aceptar(n.datos)
        self.assertEqual(N.decidir(n.datos, n.codigo, ahora=t(25)), 0)

    def test_seguridad_3_dias(self):
        n = Nodo(); n.publicar(5, entrada(5, seguridad=True)); N.poner_revisar(n.datos, True)
        e = N.estado(n.datos, n.codigo, ahora=t(6))
        self.assertTrue(e["seguridad"]); self.assertEqual(e["limite"], N._iso(t(8)))
        self.assertIn("seguridad", N.aviso(n.datos, n.codigo, "es", ahora=t(6)))
        self.assertIn("pausa", N.aviso(n.datos, n.codigo, "es", ahora=t(9)))   # al vencer, otro aviso

    def test_varias_pendientes_cuenta_la_mas_vieja(self):
        n = Nodo(); n.publicar(9, entrada(4, es="A"), entrada(8, es="B")); N.poner_revisar(n.datos, True)
        e = N.estado(n.datos, n.codigo, ahora=t(9))
        self.assertEqual(e["limite"], N._iso(t(18))); self.assertIn("A", e["texto"]); self.assertIn("B", e["texto"])

    def test_entradas_ya_instaladas_no_cuentan(self):
        n = Nodo(); (n.codigo / "SHA256SUMS.firma").write_text(firma(t(6)))
        n.publicar(9, entrada(4, es="vieja"), entrada(8, es="nueva")); N.poner_revisar(n.datos, True)
        e = N.estado(n.datos, n.codigo, ahora=t(9))
        self.assertNotIn("vieja", e["texto"]); self.assertEqual(e["limite"], N._iso(t(22)))

    def test_sin_resumen_plazo_desde_la_firma(self):
        n = Nodo(); n.publicar(5); N.poner_revisar(n.datos, True)
        e = N.estado(n.datos, n.codigo, "en", ahora=t(6))
        self.assertEqual(e["texto"], N.GENERICO["en"]); self.assertEqual(e["limite"], N._iso(t(19, 13)))

    def test_aceptar_una_vale_solo_para_esa_version(self):
        n = Nodo(); n.publicar(5, entrada(5)); N.poner_revisar(n.datos, True); N.aceptar(n.datos)
        n.publicar(7, entrada(5), entrada(7))                              # llega otra antes de instalar
        self.assertEqual(N.decidir(n.datos, n.codigo, ahora=t(8)), 1)

    def test_aviso_una_vez_y_otra_al_vencer(self):
        n = Nodo(); n.publicar(5, entrada(5)); N.poner_revisar(n.datos, True)
        self.assertTrue(N.aviso(n.datos, n.codigo, "es", ahora=t(6)))
        self.assertEqual(N.aviso(n.datos, n.codigo, "es", ahora=t(7)), "")
        N.poner_revisar(n.datos, False)
        self.assertEqual(N.aviso(n.datos, n.codigo, "es"), "")             # modo automático: sin avisos

    def test_app_mac(self):
        n = Nodo()
        self.assertTrue(N.app_permitida(n.datos, "0.8"))                   # automático
        N.poner_revisar(n.datos, True)
        self.assertFalse(N.app_permitida(n.datos, "0.8"))
        e = N.estado(n.datos, n.codigo)
        self.assertEqual(e["app"], "0.8"); self.assertFalse(e["vencido"])
        self.assertEqual(N.aceptar(n.datos), {"app": "0.8"})
        self.assertTrue(N.app_permitida(n.datos, "0.8"))

    def test_apagar_revisar_quita_la_pausa(self):
        n = Nodo(); N.poner_revisar(n.datos, True); (n.datos / N.PAUSA).touch()
        N.poner_revisar(n.datos, False)
        self.assertFalse((n.datos / N.PAUSA).exists())

    def test_windows(self):
        nov = novedades(entrada(3, windows="0.1.16"), entrada(5, es="mac", mac="0.8"))
        self.assertIsNone(N.windows_pendiente(nov, "0.1.16.0", ahora=t(10)))   # ya la tiene
        self.assertIsNone(N.windows_pendiente(nov, "0.1.15.0", ahora=t(3, 20)))  # menos de 24 h: la Store aún puede
        e = N.windows_pendiente(nov, "0.1.15.0", ahora=t(10))
        self.assertEqual(e["windows"], "0.1.16"); self.assertEqual(e["limite"], N._iso(t(17)))

    def test_publicar(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); nov = d / N.NOMBRE
            with self.assertRaises(SystemExit):
                N.nueva(nov, "x", "y", "https://otro.com/pr/1")
            N.nueva(nov, "Arreglo", "Fix", "https://github.com/nint-node/nint/pull/50", ahora=t(10))
            h = hashlib.sha256(nov.read_bytes()).hexdigest()
            (d / "SHA256SUMS").write_text(f"{h}  {N.NOMBRE}\n")
            (d / "anterior.firma").write_text(firma(t(9)))
            self.assertEqual(N.comprobar(d / "SHA256SUMS", d / "anterior.firma"), "")
            (d / "anterior.firma").write_text(firma(t(11)))
            self.assertIn("ninguna entrada nueva", N.comprobar(d / "SHA256SUMS", d / "anterior.firma"))
            (d / "SHA256SUMS").write_text("")
            self.assertIn("no está en SHA256SUMS", N.comprobar(d / "SHA256SUMS"))


if __name__ == "__main__":
    unittest.main()
