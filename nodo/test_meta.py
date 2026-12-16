"""Pruebas de nint_meta (próxima meta, mensaje de «Compartir» y aviso de la red real): python3 -m pytest test_meta.py"""
import datetime as dt
import urllib.parse

import nint_meta as M

AHORA = dt.datetime(2026, 12, 17, 12, tzinfo=dt.timezone.utc)


def test_hito_por_defecto_sin_datos():
    texto, enlace = M.hito(None, "es", 9)
    assert "GPT-OSS 120B" in texto and "OpenAI" in texto and "12 laptops" in texto and "9 nodos" in texto
    assert enlace == "https://nint.ch/es/red#hitos"
    texto, enlace = M.hito(None, "en", None)
    assert "about 12 laptops" in texto and "nodes today" not in texto and enlace.endswith("#milestones")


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
