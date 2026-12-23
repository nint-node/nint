"""Pruebas de nint_estilo.py (formas de la ventana) y nint_proponer.py (textos). Las de Tk se saltan sin pantalla."""
import base64
import os
import struct
import time
import zlib

import pytest

import nint_estilo as NE
import nint_proponer as PR


def leer_png(b64: str):
    """(ancho, alto, filas RGBA) de un PNG hecho por nint_estilo (sin filtros, 8 bits RGBA)."""
    datos = base64.b64decode(b64)
    assert datos[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(datos):
        n = struct.unpack(">I", datos[pos:pos + 4])[0]
        tipo, cuerpo = datos[pos + 4:pos + 8], datos[pos + 8:pos + 8 + n]
        assert struct.unpack(">I", datos[pos + 8 + n:pos + 12 + n])[0] == zlib.crc32(tipo + cuerpo) & 0xffffffff
        if tipo == b"IHDR":
            w, h, prof, color = struct.unpack(">IIBB", cuerpo[:10])
            assert (prof, color) == (8, 6)
        elif tipo == b"IDAT":
            idat += cuerpo
        pos += 12 + n
    crudo = zlib.decompress(idat)
    assert len(crudo) == h * (1 + 4 * w)
    filas = [crudo[y * (1 + 4 * w) + 1:(y + 1) * (1 + 4 * w)] for y in range(h)]
    return w, h, filas


def pixel(filas, x, y):
    return tuple(filas[y][4 * x:4 * x + 4])


def test_pildora_redonda_y_suave():
    w, h, f = leer_png(NE.rrect(120, 32, 16, "#e9d7a6", "#b89a5a", None))
    assert (w, h) == (120, 32)
    assert pixel(f, 0, 0)[3] == 0                         # la esquina queda fuera: transparente
    assert pixel(f, 60, 16)[3] == 255                     # el centro, lleno
    assert any(0 < pixel(f, x, 2)[3] < 255 for x in range(16))   # borde suavizado (no en escalera)
    arriba, abajo = pixel(f, 60, 1), pixel(f, 60, 30)
    assert arriba[0] > abajo[0]                           # degradado de arriba (claro) a abajo


def test_columnas_del_medio_iguales_a_las_calculadas():
    # el atajo que copia la columna del medio debe dar lo mismo que calcular cada píxel
    w, h, f = leer_png(NE.rrect(90, 30, 15, "#101017", None, "#2b2827"))
    for y in range(h):
        assert pixel(f, 40, y) == pixel(f, 60, y)


def test_esquina_de_tarjeta_con_borde():
    lado, R = 2 * 16 + 4, 16
    w, h, f = leer_png(NE.rrect(lado, lado, R, "#101017", None, "#2b2827", 1, (0, 0, R, R)))
    assert (w, h) == (R, R)
    assert pixel(f, 0, 0)[3] == 0
    assert pixel(f, R - 1, R - 1)[:3] == (0x10, 0x10, 0x17)   # hacia dentro: el color de la tarjeta
    assert pixel(f, R - 1, 0)[:3] == (0x2b, 0x28, 0x27)       # arriba del todo: el borde


def test_anillo_abierto_como_el_logo():
    w, h, f = leer_png(NE.anillo_png(140, "#e9d7a6", 1.0, brillo=0))
    c = 70
    assert pixel(f, c, c)[3] == 255                       # punto del centro
    assert pixel(f, c + 46, c)[3] == 255                  # el anillo a la derecha
    hueco = (c + round(46 * -0.40), c - round(46 * 0.92))   # arriba a la izquierda (~112°): el hueco del logo
    assert pixel(f, *hueco)[3] < 40


def test_mezcla():
    assert NE.mezcla("#000000", "#ffffff", 0) == "#000000"
    assert NE.mezcla("#000000", "#ffffff", 1) == "#ffffff"
    assert NE.mezcla("#000000", "#ffffff", .5) == "#808080"


def test_textos_proponer_en_los_dos_idiomas():
    assert set(PR.TEXTOS["es"]) == set(PR.TEXTOS["en"])
    for tipo, campos in PR.CAMPOS.items():
        assert tipo + "_d" in PR.TEXTOS["es"]
        for c in campos:
            assert c in PR.TEXTOS["es"]


def test_letras_incluidas_con_licencia():
    for f in ("Spectral-Regular.ttf", "IBMPlexMono-Regular.ttf", "OFL-Spectral.txt", "OFL-IBMPlexMono.txt"):
        assert (NE.LETRAS / f).exists(), f


def tk_o_salta():
    tk = pytest.importorskip("tkinter")
    if os.name != "nt" and not os.environ.get("DISPLAY"):
        pytest.skip("sin pantalla")
    try:
        return tk, tk.Tk()
    except tk.TclError:
        pytest.skip("sin pantalla")


def test_ventana_tarjeta_boton_interruptor_y_heroe():
    tk, r = tk_o_salta()
    try:
        F = lambda t, p="normal": ("TkDefaultFont", t, p)   # noqa: E731
        E = NE.Estilo(tk, r, F)
        t = E.tarjeta(r); t.pack(fill="x")
        b = E.boton(t, "Pausar", lambda: None, primario=True); b.pack()
        ancho = b.winfo_reqwidth()
        b.config(text="Reanudar trabajo")                 # el botón se rehace a la medida del texto
        assert b.winfo_reqwidth() > ancho and b.cget("text") == "Reanudar trabajo"
        E.pintar(t, None)                                 # tarjeta escondida: sin esquinas a la vista
        assert t._nint["deco"] == []
        E.pintar(t, NE.PANEL)
        assert len(t._nint["deco"]) == 8
        v = tk.BooleanVar(value=False); llamadas = []
        E.ajuste(r, "Solo enchufado", "Nota\nque sigue. Otra frase.\nNueva", v, lambda: llamadas.append(v.get()))
        h = E.heroe(r); h.pack(fill="x")
        tk.Label(h.der, text="Trabajando").pack()
        r.geometry("700x600"); r.update()
        inicio = time.perf_counter()
        for _ in range(40):                               # 2 s de animación a 20 cuadros por segundo
            h.animar(NE.ORO, True, True, .05)
        por_cuadro = (time.perf_counter() - inicio) / 40
        assert por_cuadro < .02, f"{por_cuadro * 1000:.1f} ms por cuadro"
    finally:
        r.destroy()
