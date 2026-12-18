"""Pruebas de nint_meta (próxima meta, mensaje de «Compartir» y aviso de la red real): python3 -m pytest test_meta.py"""
import datetime as dt
import urllib.parse

import nint_meta as M

AHORA = dt.datetime(2026, 12, 17, 12, tzinfo=dt.timezone.utc)


def test_hito_por_defecto_sin_datos():
    texto, enlace = M.hito(None, "es", 9)
    assert "GPT-OSS 120B" in texto and "OpenAI" in texto and "Auditar GPT-OSS 120B, de OpenAI: hacen falta unos 12 nodos encendidos a la vez." in texto and "9 nodos" not in texto
    assert enlace == "https://nint.ch/es/red#hitos"
    texto, enlace = M.hito(None, "en", None)
    assert "about 12 nodes switched on" in texto and "nodes today" not in texto and enlace.endswith("#milestones")


def test_hito_desde_el_servidor_y_quitado():
    d = {"hito": {"modelo": "Llama 4 Maverick", "empresa": "Meta", "laptops": 40}}
    assert "Llama 4 Maverick, de Meta" in M.hito(d, "es")[0] and "40" in M.hito(d, "es")[0]
    assert M.hito({"hito": None}, "es") is None
    malo = {"hito": {"modelo": "", "laptops": "muchas", "enlace": "https://otro.com/x"}}
    texto, enlace = M.hito(malo, "en")
    assert "GPT-OSS 120B" in texto and enlace.startswith("https://nint.ch/")


def test_aviso_red_solo_desde_su_hora():
    d = {"aviso_red": {"id": "red-definitiva", "desde": "2026-12-17T11:00:00Z"}}
    assert M.aviso_red(d, "es", AHORA - dt.timedelta(hours=2)) is None
    ident, titulo, texto = M.aviso_red(d, "es", AHORA)
    assert ident == "red-definitiva" and "en marcha" in titulo and "0" in texto and "fundador" in texto
    assert M.aviso_red({}, "es", AHORA) is None and M.aviso_red(None, "en", AHORA) is None
    assert M.aviso_red({"aviso_red": {"desde": "mañana"}}, "en", AHORA) is None
    d["aviso_red"]["texto"] = {"en": "Custom"}
    assert M.aviso_red(d, "es", AHORA)[2] == "Custom"                     # sin español: inglés


def test_mensaje_con_codigo_y_destinos():
    texto, url = M.mensaje(None, "es", "ea75565c")
    assert url == "https://nint.ch/es/nodo?invite=ea75565c" and "ea75565c" in texto and url in texto
    texto, url = M.mensaje({"compartir": {"en": "https://evil.com/"}}, "en", None)
    assert url == "https://nint.ch/node" and "code" not in texto
    for promesa in ("gana", "earn", "premio", "reward", "NINT por"):
        assert promesa not in M.t("es", "share_msg") + M.t("en", "share_msg")
    nombres = [n for n, _ in M.destinos("es", texto, url)]
    assert nombres == ["WhatsApp", "Telegram", "Correo", "X"]
    wa = dict(M.destinos("en", texto, url))["WhatsApp"]
    assert urllib.parse.unquote(wa.split("text=", 1)[1]) == texto


def test_cerrar_aviso_no_deja_hueco(monkeypatch):
    """Al pulsar «Entendido» la ventana vuelve a la altura de antes (Tk deja el marco vacío con su tamaño)."""
    import os
    import pytest
    tk = pytest.importorskip("tkinter")
    if os.name != "nt" and not os.environ.get("DISPLAY"):
        pytest.skip("sin pantalla")
    r = tk.Tk()
    try:
        C = {"NEGRO": "#000", "PANEL": "#111", "ORO": "#e9d7a6", "BLANCO": "#fff", "GRIS": "#999", "ROJO": "#f00"}
        def etiqueta(p, txt, tam, color, peso="normal", **kw):
            return tk.Label(p, text=txt, bg=C["PANEL"], fg=color, **kw)
        def boton(p, txt, orden, primario=False):
            return tk.Button(p, text=txt, command=orden)
        def tarjeta(p, padx=0, pady=0, **kw):
            return tk.Frame(p, bg=C["PANEL"], padx=padx, pady=pady)
        aj = {}
        t = M.Tarjetas(tk, r, {"etiqueta": etiqueta, "boton": boton, "tarjeta": tarjeta, "colores": C},
                       lambda: "es", lambda: {}, lambda: aj, lambda **k: aj.update(k), lambda _t: None)
        cuerpo = tk.Frame(r); cuerpo.pack()
        tk.Label(cuerpo, text="arriba").pack()
        t.w = {}
        t.montar_aviso(cuerpo)
        tk.Label(cuerpo, text="abajo").pack()
        r.update_idletasks(); sin = cuerpo.winfo_reqheight()
        t.datos = {"aviso_red": {"id": "red-definitiva", "desde": "2026-01-01T00:00:00Z",
                                 "titulo": {"es": "La red ya está en marcha"}, "texto": {"es": "Saldos desde cero."}}}
        t.w["hito"] = tk.Frame(cuerpo); t.w["compartir"] = tk.Label(cuerpo); t.w["hito_sitio"] = tk.Frame(cuerpo)
        monkeypatch.setattr(M, "hito", lambda *a: None)
        t.refrescar(); r.update_idletasks()
        con = cuerpo.winfo_reqheight()
        assert con > sin + 20
        t.cerrar_aviso(); r.update_idletasks()
        assert cuerpo.winfo_reqheight() <= sin + 2
    finally:
        r.destroy()
