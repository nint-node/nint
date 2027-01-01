"""Estilo de las ventanas de NINT (Mac y Windows), con los colores y las letras de nint.ch.

Solo Tk y la biblioteca estándar: sin librerías nuevas ni programas aparte (normas de la Store, equipos de 8 GB).
Tk no sabe redondear esquinas, así que las formas (tarjetas, botones en píldora, interruptores, el anillo del
logo y sus luces) se dibujan aquí una sola vez como PNG con los bordes suavizados y se guardan en memoria.
Animar es mover imágenes ya hechas: unas decenas de objetos por cuadro, casi nada de procesador, y solo
mientras la ventana se ve.

Uso (la ventana de Mac/Linux en nint_ventana.py y la de Windows en app-store/nint_store.py):
    nint_estilo.cargar_letras()                 # antes de tk.Tk(): Spectral e IBM Plex Mono (carpeta letras/)
    E = nint_estilo.Estilo(tk, raiz, F, mac)    # F(tam, peso) -> letra del texto normal
    E.tarjeta(padre, padx=14, pady=12)          # tk.Frame con esquinas redondeadas (se usa como un Frame)
    E.boton(padre, "Pausar", orden, primario=True)
    E.chip(padre, "● Activo", color)            # etiqueta en píldora, sin clic
    E.ajuste(padre, titulo, nota, var, orden)   # fila de ajuste con interruptor
    marco, entrada = E.campo(padre, ancho=18)   # campo de texto redondeado
    E.cabecera(ventana, titulo)                 # título de una ventana secundaria
    E.ventana(top)                              # barra de título oscura (Windows 10/11 y Mac)
    h = E.heroe(padre)                          # tarjeta grande del estado con el anillo y sus luces
"""
import base64
import math
import os
import random
import struct
import sys
import zlib
from pathlib import Path

# ---- colores (los mismos de nint.ch) --------------------------------------------------------------------
NEGRO = "#050507"           # fondo (--bg)
FONDO2 = "#0b0b10"          # campos de texto (--bg2)
PANEL = "#101017"           # tarjetas
PANEL2 = "#17161e"          # botón secundario
BORDE = "#2b2827"           # línea dorada al 14 % sobre el panel (--line)
ORO = "#e9d7a6"             # --gold
ORO2 = "#b89a5a"            # --gold2
ORO_SUAVE = "#8a7d5c"
ASCUA = "#e3a35a"           # --ember
BLANCO = "#ece7dc"          # --ink
GRIS = "#a39e92"            # --dim
TENUE = "#7d786d"           # notas al pie
ROJO = "#e0796b"
VERDE = "#9fd3a5"
HIELO = "#b9d2ff"           # --ice

LETRAS = Path(__file__).resolve().parent / "letras"
SERIF = "Spectral"
MONO = "IBM Plex Mono"


def _rgb(c: str) -> tuple:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def mezcla(a: str, b: str, t: float) -> str:
    """Color entre a (t=0) y b (t=1)."""
    x, y = _rgb(a), _rgb(b)
    return "#%02x%02x%02x" % tuple(round(x[i] + (y[i] - x[i]) * t) for i in range(3))


# ---- letras de la web ------------------------------------------------------------------------------------
def cargar_letras(carpeta: Path = LETRAS) -> int:
    """Pone Spectral e IBM Plex Mono (OFL) a disposición de este proceso, sin instalarlas en el sistema.
    Llamar antes de tk.Tk(). Devuelve cuántas cargó; si falla, la ventana usa las letras del sistema."""
    hechas = 0
    try:
        ficheros = sorted(Path(carpeta).glob("*.ttf"))
    except OSError:
        return 0
    for f in ficheros:
        try:
            if os.name == "nt":
                import ctypes
                if ctypes.windll.gdi32.AddFontResourceExW(str(f), 0x10, 0):        # FR_PRIVATE: solo esta app
                    hechas += 1
            elif sys.platform == "darwin":
                import ctypes
                cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
                ct = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreText.framework/CoreText")
                cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
                cf.CFURLCreateFromFileSystemRepresentation.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                                                       ctypes.c_long, ctypes.c_bool]
                cf.CFRelease.argtypes = [ctypes.c_void_p]
                ct.CTFontManagerRegisterFontsForURL.restype = ctypes.c_bool
                ct.CTFontManagerRegisterFontsForURL.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
                ruta = str(f).encode("utf-8")
                url = cf.CFURLCreateFromFileSystemRepresentation(None, ruta, len(ruta), False)
                if url:
                    if ct.CTFontManagerRegisterFontsForURL(url, 1, None):         # kCTFontManagerScopeProcess
                        hechas += 1
                    cf.CFRelease(url)
        except Exception:
            pass
    return hechas


# ---- dibujo de formas con bordes suaves (PNG en memoria) -------------------------------------------------
def _png(w: int, h: int, filas: list) -> str:
    """filas: h listas de w*4 floats (r, g, b premultiplicados 0-255 y alfa 0-1) -> PNG RGBA en base64."""
    crudo = bytearray()
    for f in filas:
        crudo.append(0)
        for i in range(0, w * 4, 4):
            a = f[i + 3]
            if a <= 0.002:
                crudo += b"\0\0\0\0"; continue
            crudo += bytes((min(255, int(f[i] / a + .5)), min(255, int(f[i + 1] / a + .5)),
                            min(255, int(f[i + 2] / a + .5)), min(255, int(a * 255 + .5))))

    def trozo(tipo, datos):
        return struct.pack(">I", len(datos)) + tipo + datos + struct.pack(">I", zlib.crc32(tipo + datos) & 0xffffffff)
    png = (b"\x89PNG\r\n\x1a\n" + trozo(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
           + trozo(b"IDAT", zlib.compress(bytes(crudo), 6)) + trozo(b"IEND", b""))
    return base64.b64encode(png).decode("ascii")


def _sobre(fila: list, x: int, color: tuple, a: float):
    """Pinta un píxel encima (alfa a) del que ya hay."""
    if a <= 0:
        return
    i = x * 4; k = 1 - a
    fila[i] = color[0] * a + fila[i] * k
    fila[i + 1] = color[1] * a + fila[i + 1] * k
    fila[i + 2] = color[2] * a + fila[i + 2] * k
    fila[i + 3] = a + fila[i + 3] * k


def _cl(v: float) -> float:
    return 0.0 if v <= 0 else 1.0 if v >= 1 else v


def _cob_rrect(px, py, cx, cy, hx, hy, r):
    """Cuánto cubre (0-1) un rectángulo redondeado de centro (cx, cy) y medio tamaño (hx, hy) el píxel (px, py)."""
    qx = abs(px - cx) - hx + r
    qy = abs(py - cy) - hy + r
    if qx > 0 and qy > 0:
        d = math.hypot(qx, qy) - r
    else:
        d = max(qx, qy) - r
    return _cl(.5 - d)


def rrect(w: int, h: int, r: float, arriba: str, abajo: str = None, borde: str = None, grueso: float = 1.0,
          zona=None) -> str:
    """PNG (base64) de un rectángulo redondeado w x h con relleno en degradado vertical y borde opcional.
    zona=(x0, y0, x1, y1): solo esa parte (para las esquinas de las tarjetas)."""
    x0, y0, x1, y1 = zona or (0, 0, w, h)
    ancho = x1 - x0
    c_arr, c_aba = _rgb(arriba), _rgb(abajo or arriba)
    c_bor = _rgb(borde) if borde else None
    cx, cy = w / 2, h / 2
    filas = []
    for y in range(y0, y1):
        py = y + .5
        t = py / h
        relleno = tuple(c_arr[i] + (c_aba[i] - c_arr[i]) * t for i in range(3))
        fila = [0.0] * (ancho * 4)
        # Entre las dos esquinas, cada columna es igual: se calcula una y se copia (mucho más rápido).
        medio_ini, medio_fin = int(r) + 2, w - int(r) - 2
        muestra = None
        for x in range(x0, x1):
            if medio_ini <= x < medio_fin and muestra is not None:
                j = (x - x0) * 4
                fila[j:j + 4] = muestra
                continue
            px = x + .5
            j = x - x0
            if c_bor:
                fuera = _cob_rrect(px, py, cx, cy, w / 2, h / 2, r)
                dentro = _cob_rrect(px, py, cx, cy, w / 2 - grueso, h / 2 - grueso, max(0.0, r - grueso))
                _sobre(fila, j, c_bor, fuera)
                _sobre(fila, j, relleno, dentro)
            else:
                _sobre(fila, j, relleno, _cob_rrect(px, py, cx, cy, w / 2, h / 2, r))
            if x == medio_ini:
                muestra = fila[j * 4:j * 4 + 4]
        filas.append(fila)
    return _png(ancho, y1 - y0, filas)


def _lienzo(w, h):
    return [[0.0] * (w * 4) for _ in range(h)]


def anillo_png(lado: int, color: str, k: float = 1.0, brillo: float = .22, grueso: float = None) -> str:
    """El logo de NINT (anillo abierto con puntas redondas y punto en el centro) con un halo suave."""
    c = _rgb(color)
    filas = _lienzo(lado, lado)
    cx = cy = lado / 2
    R, t, p = 46 * k, max(6 * k, grueso or 0), max(9 * k, (grueso or 0) * 1.4)
    R = min(R, lado / 2 - t / 2 - .6)
    ini, ext = 90.0, 316.0                                  # como el logo: empieza arriba, en el sentido del reloj
    ext_rad = [math.radians(ini), math.radians(ini - ext)]
    puntas = [(cx + R * math.cos(a), cy - R * math.sin(a)) for a in ext_rad]
    for y in range(lado):
        py = y + .5
        fila = filas[y]
        for x in range(lado):
            px = x + .5
            dx, dy = px - cx, cy - py
            r = math.hypot(dx, dy)
            # halo: brillo suave alrededor del anillo y del punto
            halo = brillo * (math.exp(-((r - R) / (9 * k)) ** 2) * .55 + math.exp(-(r / (16 * k)) ** 2) * .5)
            if halo > .004:
                _sobre(fila, x, c, min(1.0, halo))
            ang = math.degrees(math.atan2(dy, dx))
            delta = (ini - ang) % 360
            if delta <= ext:
                d = abs(r - R) - t / 2
            else:
                d = min(math.hypot(px - puntas[0][0], py - puntas[0][1]),
                        math.hypot(px - puntas[1][0], py - puntas[1][1])) - t / 2
            _sobre(fila, x, c, _cl(.5 - d))
            _sobre(fila, x, c, _cl(.5 - (r - p)))
    return _png(lado, lado, filas)


def luz_png(lado: int, color: str, nucleo: float, alfa: float = 1.0, nucleo_color: str = "#fff6df") -> str:
    """Una luz redonda: núcleo claro y resplandor que se apaga hacia fuera (las luces que giran)."""
    c, n = _rgb(color), _rgb(nucleo_color)
    filas = _lienzo(lado, lado)
    m = lado / 2
    for y in range(lado):
        fila = filas[y]
        for x in range(lado):
            r = math.hypot(x + .5 - m, y + .5 - m)
            _sobre(fila, x, c, alfa * .75 * math.exp(-(r / (m * .45)) ** 2))
            _sobre(fila, x, n, alfa * _cl(.5 - (r - nucleo)))
    return _png(lado, lado, filas)


# ---- la capa de Tk -----------------------------------------------------------------------------------------
class Estilo:
    def __init__(self, tk, raiz, F, mac: bool = False):
        import tkinter.font as tkfont
        self.tk, self.r, self.F, self.mac = tk, raiz, F, mac
        self.tkfont = tkfont
        self._img = {}
        self._fuentes = {}
        try:
            familias = set(tkfont.families(raiz))
        except Exception:
            familias = set()
        self.serif = SERIF if SERIF in familias else ("Iowan Old Style" if mac else "Georgia")
        self.mono = MONO if MONO in familias else ("Menlo" if mac else "Consolas")
        self.mezcla_oro = mezcla(PANEL, ORO, .45)          # borde dorado de las tarjetas que avisan
        self.esc = 1.25 if mac else 1.0                     # en Mac los puntos de Tk salen más pequeños
        try:                                                # Windows al 125-200 %: las formas crecen con la letra
            self.k = 1.0 if mac else max(1.0, min(2.5, raiz.winfo_fpixels("1i") / 96))
        except Exception:
            self.k = 1.0

    # letras
    def Ft(self, tam, peso="normal"):
        """Títulos: Spectral, como nint.ch."""
        return (self.serif, round(tam * self.esc), peso)

    def Fm(self, tam, peso="normal"):
        """Cifras y códigos: IBM Plex Mono."""
        return (self.mono, round(tam * self.esc), peso)

    def _medida(self, fuente) -> tuple:
        f = self._fuentes.get(fuente)
        if f is None:
            f = self._fuentes[fuente] = self.tkfont.Font(root=self.r, font=fuente)
        return f

    def foto(self, clave, hacer):
        """Imagen guardada por clave; hacer() devuelve el PNG en base64 la primera vez."""
        im = self._img.get(clave)
        if im is None:
            im = self._img[clave] = self.tk.PhotoImage(master=self.r, data=hacer(), format="png")
        return im

    # ventanas
    def ventana(self, top, fondo: str = NEGRO):
        """Fondo oscuro y barra de título oscura (Windows 10 1809+ y 11; Mac con Tk 8.6.10+)."""
        try:
            top.configure(bg=fondo)
        except Exception:
            pass
        if os.name == "nt":
            try:
                import ctypes
                top.update_idletasks()
                hwnd = ctypes.windll.user32.GetParent(top.winfo_id()) or top.winfo_id()
                si = ctypes.c_int(1)
                for atr in (20, 19):                        # DWMWA_USE_IMMERSIVE_DARK_MODE (nuevo y viejo)
                    if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, atr, ctypes.byref(si), 4) == 0:
                        break
                r, g, b = _rgb(fondo)
                color = ctypes.c_int(r | (g << 8) | (b << 16))
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), 4)   # Windows 11
            except Exception:
                pass
        elif sys.platform == "darwin":
            try:
                top.tk.call("::tk::unsupported::MacWindowStyle", "appearance", top._w, "darkaqua")
            except Exception:
                pass

    def cabecera(self, padre, titulo: str, sub: str = None, ancho: int = 520):
        """Título de una ventana secundaria: Spectral grande, una raya dorada corta y, si hay, una frase."""
        tk = self.tk
        f = tk.Frame(padre, bg=padre["bg"]); f.pack(fill="x", anchor="w", pady=(0, 14))
        tk.Label(f, text=titulo, bg=padre["bg"], fg=BLANCO, font=self.Ft(19)).pack(anchor="w")
        tk.Frame(f, bg=ORO2, height=max(1, round(self.k)), width=round(36 * self.k)).pack(anchor="w", pady=(6, 0))
        if sub:
            tk.Label(f, text=sub, bg=padre["bg"], fg=GRIS, font=self.F(10), wraplength=ancho,
                     justify="left").pack(anchor="w", pady=(10, 0))
        return f

    def seccion(self, padre, texto: str):
        """Rótulo pequeño en mayúsculas, dorado apagado (como «ÚLTIMO HALLAZGO»)."""
        return self.tk.Label(padre, text=texto.upper(), bg=padre["bg"], fg=ORO_SUAVE, font=self.F(8, "bold"))

    # tarjetas
    def _esquinas(self, fondo, borde, radio, fuera):
        R = radio
        lado = 2 * R + 4
        claves = []
        for nombre, zona in (("nw", (0, 0, R, R)), ("ne", (lado - R, 0, lado, R)),
                             ("sw", (0, lado - R, R, lado)), ("se", (lado - R, lado - R, lado, lado))):
            claves.append(self.foto(("esq", nombre, fondo, borde, R),
                                    lambda z=zona: rrect(lado, lado, R, fondo, None, borde, max(1.0, round(self.k)), z)))
        return claves

    def tarjeta(self, padre, fondo: str = PANEL, borde: str = BORDE, radio: int = 16, **kw):
        """Un tk.Frame normal (se le meten cosas y se coloca igual) con esquinas redondeadas y borde fino."""
        tk = self.tk
        kw.setdefault("padx", 14); kw.setdefault("pady", 12)
        f = tk.Frame(padre, bg=fondo, bd=0, highlightthickness=0, **kw)
        f._nint = {"deco": [], "radio": round(radio * self.k), "fondo": fondo, "borde": borde}
        self.pintar(f, fondo, borde)
        return f

    def pintar(self, f, fondo: str = "", borde: str = ""):
        """Cambia el color de una tarjeta. fondo=None: la tarjeta desaparece (queda del color de fuera)."""
        tk = self.tk
        d = f._nint
        for x in d["deco"]:
            x.destroy()
        d["deco"] = []
        fuera = f.master["bg"]
        if fondo is None:
            f.configure(bg=fuera); d["fondo"] = None
            return
        fondo = fondo or d["fondo"] or PANEL
        borde = d["borde"] if borde == "" else borde
        d["fondo"], d["borde"] = fondo, borde
        f.configure(bg=fondo)
        R = d["radio"]
        g = max(1, round(self.k))
        nw, ne, sw, se = self._esquinas(fondo, borde or fondo, R, fuera)
        for img, pos in ((nw, dict(x=0, y=0)), (ne, dict(relx=1, x=-R, y=0)),
                         (sw, dict(x=0, rely=1, y=-R)), (se, dict(relx=1, x=-R, rely=1, y=-R))):
            lb = tk.Label(f, image=img, bg=fuera, bd=0, highlightthickness=0)
            lb.place(width=R, height=R, bordermode="ignore", **pos); d["deco"].append(lb)
        if borde:
            for pos in (dict(x=R, y=0, relwidth=1, width=-2 * R, height=g),
                        dict(x=R, rely=1, y=-g, relwidth=1, width=-2 * R, height=g),
                        dict(x=0, y=R, relheight=1, height=-2 * R, width=g),
                        dict(relx=1, x=-g, y=R, relheight=1, height=-2 * R, width=g)):
                ln = tk.Frame(f, bg=borde, bd=0, highlightthickness=0)
                ln.place(bordermode="ignore", **pos); d["deco"].append(ln)
        for x in d["deco"]:
            x.lift()

    # píldoras: botones y chips
    def _pildora(self, w, h, arriba, abajo, borde):
        return self.foto(("pil", w, h, arriba, abajo, borde),
                         lambda: rrect(w, h, h / 2, arriba, abajo, borde, max(1.0, round(self.k))))

    ESTILOS = {
        "primario": dict(arriba="#f3e6c0", abajo="#d6c08b", borde=None, texto=NEGRO,
                         h_arriba="#fbf0d2", h_abajo="#e2cd98", h_borde=None),
        "normal": dict(arriba=PANEL2, abajo="#121118", borde="#3a352c", texto=BLANCO,
                       h_arriba="#201e26", h_abajo="#18171e", h_borde=ORO2),
        "suave": dict(arriba="#1a1810", abajo="#15140e", borde="#3d3624", texto=ORO,
                      h_arriba="#211e14", h_abajo="#1a1811", h_borde=ORO2),
    }

    def _hacer_pildora(self, padre, texto, tam, peso, estilo, orden=None, padx=16, pady=7, mono=False):
        tk, est = self.tk, self
        fuente = self.Fm(tam, peso) if mono else self.F(tam, peso)

        class Pildora(tk.Label):
            def __init__(s):
                s._t, s._e, s._sobre = texto, dict(estilo), False
                tk.Label.__init__(s, padre, bd=0, highlightthickness=0, compound="center", padx=0, pady=0,
                                  bg=padre["bg"], font=fuente, cursor="hand2" if orden else "")
                s._pintar()

            def _pintar(s):
                e = s._e
                m = est._medida(fuente)
                w = max(round(m.measure(s._t) + 2 * padx * est.k), round(28 * est.k))
                h = round(m.metrics("linespace") + 2 * pady * est.k)
                hv = "h_" if s._sobre and orden else ""
                img = est._pildora(w, h, e[hv + "arriba"] if hv + "arriba" in e else e["arriba"],
                                   e.get(hv + "abajo", e["abajo"]), e.get(hv + "borde", e["borde"]))
                tk.Label.configure(s, image=img, text=s._t, fg=e["texto"], bg=s.master["bg"],
                                   activebackground=s.master["bg"])
                s._imagen = img

            def configure(s, cnf=None, **kw):
                if cnf:
                    kw.update(cnf)
                cambio = False
                if "text" in kw:
                    s._t = kw.pop("text"); cambio = True
                if "estilo" in kw:
                    s._e = dict(kw.pop("estilo")); cambio = True
                if "fg" in kw:
                    s._e["texto"] = kw.pop("fg"); cambio = True
                kw.pop("bg", None); kw.pop("background", None)
                if kw:
                    tk.Label.configure(s, **kw)
                if cambio or not kw:
                    s._pintar()
            config = configure

        p = Pildora()
        if orden:
            def entra(_e):
                p._sobre = True; p._pintar()

            def sale(_e):
                p._sobre = False; p._pintar()
            p.bind("<Enter>", entra); p.bind("<Leave>", sale)
            p.bind("<Button-1>", lambda _e: orden())
        return p

    def boton(self, padre, texto, orden, primario=False, tam=10, estilo=None):
        e = self.ESTILOS[estilo or ("primario" if primario else "normal")]
        return self._hacer_pildora(padre, texto, tam, "bold" if primario else "normal", e, orden)

    def chip(self, padre, texto, color=ORO, fondo=None, borde=None, tam=8, peso="bold"):
        """Etiqueta en píldora (estado, fundador…). El color de fondo sale del texto si no se da."""
        fondo = fondo or mezcla(padre["bg"], color, .12)
        borde = borde if borde is not None else mezcla(padre["bg"], color, .32)
        return self._hacer_pildora(padre, texto, tam, peso,
                                   dict(arriba=fondo, abajo=fondo, borde=borde, texto=color), None, padx=10, pady=3)

    def estilo_chip(self, padre_bg, color):
        return dict(arriba=mezcla(padre_bg, color, .12), abajo=mezcla(padre_bg, color, .12),
                    borde=mezcla(padre_bg, color, .32), texto=color)

    # interruptor y filas de ajustes
    def interruptor(self, padre, var, orden=None):
        tk = self.tk
        k = self.k
        w, h = round(42 * k), round(24 * k)

        def imagen(si: bool, fondo_fuera: str):
            def hacer():
                filas = _lienzo(w, h)
                base = _rgb("#d9c48f" if si else "#2a2830")
                for y in range(h):
                    for x in range(w):
                        _sobre(filas[y], x, base, _cob_rrect(x + .5, y + .5, w / 2, h / 2, w / 2, h / 2, h / 2))
                bola = _rgb(NEGRO if si else "#9c978c")
                bx = w - h / 2 if si else h / 2
                rr = h / 2 - 3.2 * k
                for y in range(h):
                    for x in range(w):
                        _sobre(filas[y], x, bola, _cl(.5 - (math.hypot(x + .5 - bx, y + .5 - h / 2) - rr)))
                return _png(w, h, filas)
            return self.foto(("int", si, w, h), hacer)

        lb = tk.Label(padre, bd=0, highlightthickness=0, bg=padre["bg"], cursor="hand2")

        def pintar(*_):
            try:
                lb.configure(image=imagen(bool(var.get()), padre["bg"]))
            except Exception:
                pass

        def clic(_e=None):
            var.set(not var.get())
            if orden:
                orden()
        lb.bind("<Button-1>", clic)
        lb._clic = clic
        var.trace_add("write", pintar)
        pintar()
        return lb

    def ajuste(self, padre, titulo, nota, var, orden=None, ancho=430):
        """Una tarjeta de ajuste: título y explicación a la izquierda, interruptor a la derecha."""
        tk = self.tk
        t = self.tarjeta(padre, padx=16, pady=12)
        t.pack(fill="x", pady=(0, 10))
        izq = tk.Frame(t, bg=PANEL); izq.pack(side="left", fill="x", expand=True)
        sw = self.interruptor(t, var, orden); sw.pack(side="right", padx=(14, 0), anchor="n", pady=(2, 0))
        tt = tk.Label(izq, text=titulo, bg=PANEL, fg=BLANCO, font=self.F(10, "bold"), wraplength=ancho,
                      justify="left", cursor="hand2")
        tt.pack(anchor="w")
        tt.bind("<Button-1>", sw._clic)
        if nota:
            import re                                   # saltos de línea a mano de los textos viejos: fuera,
            nota = re.sub(r"(?<![.:!?])\n", " ", nota)  # salvo los que separan frases
            tk.Label(izq, text=nota, bg=PANEL, fg=GRIS, font=self.F(9), wraplength=ancho,
                     justify="left").pack(anchor="w", pady=(4, 0))
        return t

    # campos de texto
    def campo(self, padre, ancho: int = 20, texto: str = "", solo_leer: bool = False, show: str = "",
              fuente=None, color: str = BLANCO, justify: str = "left"):
        """(marco, entrada): un tk.Entry dentro de una caja redondeada que se ilumina en dorado al escribir."""
        tk = self.tk
        marco = self.tarjeta(padre, fondo=FONDO2, borde=BORDE, radio=10, padx=12, pady=6)
        e = tk.Entry(marco, width=ancho, bd=0, relief="flat", highlightthickness=0, bg=FONDO2, fg=color,
                     insertbackground=ORO, readonlybackground=FONDO2, disabledbackground=FONDO2,
                     selectbackground=ORO2, selectforeground=NEGRO, font=fuente or self.F(11), show=show,
                     justify=justify)
        e.pack(fill="x", expand=True, ipady=2)
        if texto:
            e.insert(0, texto)
        if solo_leer:
            e.configure(state="readonly")
        else:
            e.bind("<FocusIn>", lambda _e: self.pintar(marco, FONDO2, ORO2), add="+")
            e.bind("<FocusOut>", lambda _e: self.pintar(marco, FONDO2, BORDE), add="+")
        return marco, e

    # menú (Compartir)
    def menu(self, padre):
        return self.tk.Menu(padre, tearoff=0, bg=PANEL2, fg=BLANCO, activebackground=ORO, activeforeground=NEGRO,
                            bd=0, relief="flat", font=self.F(10))

    # tarjeta grande del estado
    def heroe(self, padre):
        return Heroe(self, padre)


class Heroe:
    """Tarjeta grande del estado: a la izquierda el anillo del logo con una luz que lo recorre mientras trabaja
    (y polvo dorado que flota, como las luces de nint.ch); a la derecha, un marco normal (self.der) para textos.
    animar(fase_color, gira, activo) se llama en cada latido; parado/minimizado no se dibuja nada."""

    COLA = 9

    def __init__(self, E: Estilo, padre):
        tk = E.tk
        self.E, k = E, E.k
        self.k = k
        self.izq = round(164 * k)                           # ancho de la zona del anillo
        self.pad = round(14 * k)
        self.cv = tk.Canvas(padre, bg=padre["bg"], highlightthickness=0, bd=0, height=round(150 * k))
        self.der = tk.Frame(self.cv, bg=PANEL)
        self.item = self.cv.create_window(self.izq, self.pad, window=self.der, anchor="nw")
        self.W, self.H = 600, round(190 * k)
        self.angulo, self.color, self.t = 90.0, ORO, 0.0
        self.lado = round(104 * k)
        self.cx, self.cy = self.izq / 2 + round(6 * k), self.H / 2
        rnd = random.Random(7)
        self.polvo = [[rnd.uniform(0, 1), rnd.uniform(0, 1), rnd.uniform(.2, 1), rnd.uniform(0, 6.3),
                       rnd.choice((1, 1, 1.5, 2))] for _ in range(26)]
        self.cv.bind("<Configure>", self._medidas)
        self.der.bind("<Configure>", self._medidas)
        self._dibujado = False

    def pack(self, **kw):
        self.cv.pack(**kw)

    def _medidas(self, _e=None):
        W = max(self.cv.winfo_width(), 300)
        H = max(round(150 * self.k), self.der.winfo_reqheight() + 2 * self.pad)
        if int(self.cv["height"]) != H:
            self.cv.configure(height=H)
        self.cv.itemconfigure(self.item, width=max(100, W - self.izq - self.pad))
        self.cv.coords(self.item, self.izq, (H - self.der.winfo_reqheight()) / 2)
        if (W, H) != (self.W, self.H) or not self._dibujado:
            self.W, self.H = W, H
            self.cy = H / 2
            self._fondo()

    def _fondo(self):
        E, cv, k = self.E, self.cv, self.k
        cv.delete("fondo")
        W, H = self.W, self.H
        R = round(20 * k)
        g = max(1, round(k))
        lado = 2 * R + 4
        zonas = {"nw": (0, 0, R, R), "ne": (lado - R, 0, lado, R), "sw": (0, lado - R, R, lado),
                 "se": (lado - R, lado - R, lado, lado)}
        im = {n: E.foto(("esq", n, PANEL, BORDE, R), lambda z=z: rrect(lado, lado, R, PANEL, None, BORDE, g, z))
              for n, z in zonas.items()}
        cv.create_rectangle(R, 0, W - R, H, fill=PANEL, width=0, tags="fondo")
        cv.create_rectangle(0, R, W, H - R, fill=PANEL, width=0, tags="fondo")
        cv.create_image(0, 0, image=im["nw"], anchor="nw", tags="fondo"); cv.create_image(W, 0, image=im["ne"], anchor="ne", tags="fondo")
        cv.create_image(0, H, image=im["sw"], anchor="sw", tags="fondo"); cv.create_image(W, H, image=im["se"], anchor="se", tags="fondo")
        for x0, y0, x1, y1 in ((R, 0, W - R, g), (R, H - g, W - R, H), (0, R, g, H - R), (W - g, R, W, H - R)):
            cv.create_rectangle(x0, y0, x1, y1, fill=BORDE, width=0, tags="fondo")
        # polvo dorado (detrás de todo lo demás)
        for p in self.polvo:
            cv.create_oval(0, 0, 0, 0, width=0, fill=PANEL, tags=("fondo", "polvo"))
        self.anillo = cv.create_image(self.cx, self.cy, tags=("fondo", "anillo"))
        self.luces = []
        for i in range(self.COLA):
            self.luces.append(cv.create_image(self.cx, self.cy, state="hidden", tags="fondo"))
        self.halo = cv.create_image(self.cx, self.cy, state="hidden", tags="fondo")
        cv.tag_raise(self.item)
        self._dibujado = True
        self._luces_vistas = False
        self._halo_visto = None
        for p in self.polvo:
            del p[5:]
        self._pintar_anillo()

    def _img_luz(self, i):
        k = self.k
        f = 1 - i / self.COLA
        lado = max(8, round((30 - i * 1.8) * k))
        return self.E.foto(("luz", i, lado), lambda: luz_png(lado, ORO, max(1.0, (3.6 - i * .28) * k), f ** 1.1))

    def _pintar_anillo(self):
        lado = self.lado
        c = self.color
        img = self.E.foto(("anillo", c, lado), lambda: anillo_png(lado, c, self.k))
        self.cv.itemconfigure(self.anillo, image=img)
        self.cv.coords(self.anillo, self.cx, self.cy)

    def animar(self, color: str, gira: bool, activo: bool, paso: float):
        """paso: segundos desde el último cuadro."""
        if not self._dibujado:
            return
        cv, k = self.cv, self.k
        if color != self.color:
            self.color = color; self._pintar_anillo()
        self.t += paso
        R = 46 * k
        self.cuadro = getattr(self, "cuadro", 0) + 1
        if gira:
            self.angulo = (self.angulo - paso * 150) % 360  # una vuelta cada ~2,4 s
            if not self._luces_vistas:                       # las imágenes se ponen una vez, luego solo se mueven
                for i, it in enumerate(self.luces):
                    cv.itemconfigure(it, image=self._img_luz(i), state="normal")
                for it in reversed(self.luces):
                    cv.tag_raise(it)
                self._luces_vistas = True
            for i, it in enumerate(self.luces):
                a = math.radians(self.angulo + i * 4.2)
                cv.coords(it, self.cx + R * math.cos(a), self.cy - R * math.sin(a))
        elif self._luces_vistas:
            for it in self.luces:
                cv.itemconfigure(it, state="hidden")
            self._luces_vistas = False
        # el punto del centro respira mientras el nodo está en marcha
        if activo and not gira:
            nivel = int((math.sin(self.t * 2.1) + 1) / 2 * 5.99)
            lh = round(56 * k)
            img = self.E.foto(("halo", nivel, lh), lambda: luz_png(lh, ORO, 0, .10 + nivel * .07))
            if (img, self.cx, self.cy) != self._halo_visto:  # tocarlo sin cambios redibuja el lienzo entero
                cv.itemconfigure(self.halo, image=img, state="normal"); cv.coords(self.halo, self.cx, self.cy)
                self._halo_visto = (img, self.cx, self.cy)
        elif self._halo_visto:
            cv.itemconfigure(self.halo, state="hidden")
            self._halo_visto = None
        # polvo: sube despacio y titila (a 10 cuadros por segundo: no hace falta más); quieto y apagado en pausa
        self._polvo_paso = getattr(self, "_polvo_paso", 0.0) + paso
        if gira and self.cuadro % 2:
            return
        paso, self._polvo_paso = self._polvo_paso, 0.0
        x0, x1, y0, y1 = 14 * k, self.izq - 6 * k, 14 * k, self.H - 14 * k
        vel = (.018 if gira else .007) if activo else 0.0
        for p, it in zip(self.polvo, cv.find_withtag("polvo")):
            p[1] = (p[1] - vel * paso * p[2] * 3) % 1
            p[0] = (p[0] + vel * paso * math.sin(self.t * .7 + p[3]) * .8) % 1
            x, y = x0 + p[0] * (x1 - x0), y0 + p[1] * (y1 - y0)
            # no tapar el anillo: se apaga cerca de él
            dr = abs(math.hypot(x - self.cx, y - self.cy) - R)
            luz = (.25 + .45 * (math.sin(self.t * 1.3 * p[2] + p[3]) + 1) / 2) * (1 if activo else .35)
            luz *= _cl((dr - 6 * k) / (14 * k))
            s = p[4] * k / 2 + .5
            cv.coords(it, x - s, y - s, x + s, y + s)
            nivel = round(luz * 12)                          # 13 tonos: solo se cambia si cambia el tono
            if p[5:] != [nivel, self.color]:
                p[5:] = [nivel, self.color]
                cv.itemconfigure(it, fill=mezcla(PANEL, self.color, nivel / 12))


def barra_voto(tk, padre, si_pct, no_pct, k: float = 1.0, ancho: int = 360):
    """Barra fina con el reparto de una votación: sí en dorado, no en gris, lo que falta en oscuro."""
    alto = max(4, round(6 * k)); ancho = round(ancho * k)
    cv = tk.Canvas(padre, width=ancho, height=alto, bg=padre["bg"], highlightthickness=0, bd=0)
    try:
        si, no = max(0.0, min(100.0, float(si_pct))), max(0.0, min(100.0, float(no_pct)))
    except (TypeError, ValueError):
        si = no = 0.0
    cv.create_line(alto / 2, alto / 2, ancho - alto / 2, alto / 2, width=alto, fill="#23212a", capstyle="round")
    xs = alto / 2 + (ancho - alto) * si / 100
    xn = xs + (ancho - alto) * no / 100
    if no > 0:
        cv.create_line(alto / 2, alto / 2, xn, alto / 2, width=alto, fill="#55524b", capstyle="round")
    if si > 0:
        cv.create_line(alto / 2, alto / 2, xs, alto / 2, width=alto, fill=ORO, capstyle="round")
    return cv
