"""Que las ventanas de NINT quepan en cualquier pantalla (portátiles pequeños, Windows con letra al 150 %…).

Dos piezas, las usan la ventana de Windows (app-store/nint_store.py) y la de Mac/Linux (nint_ventana.py):
  desplazable(tk, ventana, fondo) -> marco donde va el contenido; si no cabe aparece una barra a la derecha
                                     y se baja con la rueda del ratón o el panel táctil. Si cabe, no se ve nada nuevo.
  encajar(ventana, marco, ...)    -> tamaño = lo que pide el contenido, pero nunca más que la parte libre de la
                                     pantalla (sin barra de tareas ni Dock); la ventana se puede agrandar y achicar.
Las medidas de Tk y las de la pantalla van en las mismas unidades, también con la escala de Windows, así que
no hace falta calcular la escala a mano.
"""
import os
import sys


def barra_fina(tk, ventana, fondo: str, orden):
    """Barra de desplazamiento fina y redondeada (la de Tk es gris y ancha); se usa igual que tk.Scrollbar."""
    cv = tk.Canvas(ventana, width=14, bg=fondo, highlightthickness=0, bd=0)
    st = {"lo": 0.0, "hi": 1.0, "agarre": None, "sobre": False}

    def medidas():
        h = max(cv.winfo_height(), 20)
        return h, 6 + st["lo"] * (h - 12), 6 + st["hi"] * (h - 12)

    def pintar(_e=None):
        cv.delete("all")
        _h, y0, y1 = medidas()
        activa = st["sobre"] or st["agarre"] is not None
        cv.create_line(7, y0 + 3, 7, max(y0 + 3, y1 - 3), width=6 if activa else 4, capstyle="round",
                       fill="#b89a5a" if activa else "#3d3a34")

    def poner(lo, hi):
        st["lo"], st["hi"] = float(lo), float(hi); pintar()

    def pulsar(e):
        h, y0, y1 = medidas()
        if y0 <= e.y <= y1:
            st["agarre"] = e.y - y0
        else:                                                 # clic fuera: salta hasta ahí
            orden("moveto", max(0.0, (e.y - 6) / (h - 12) - (st["hi"] - st["lo"]) / 2))
        pintar()

    def arrastrar(e):
        if st["agarre"] is not None:
            h = medidas()[0]
            orden("moveto", (e.y - st["agarre"] - 6) / (h - 12))

    def soltar(_e):
        st["agarre"] = None; pintar()

    def sobre(si):
        st["sobre"] = si; pintar()
    cv.bind("<Configure>", pintar); cv.bind("<Button-1>", pulsar); cv.bind("<B1-Motion>", arrastrar)
    cv.bind("<ButtonRelease-1>", soltar)
    cv.bind("<Enter>", lambda _e: sobre(True)); cv.bind("<Leave>", lambda _e: sobre(False))
    cv.set = poner
    return cv


PASO = 20                                                     # píxeles por paso de la hoja


def desplazable(tk, ventana, fondo: str, padx: int = 0, pady: int = 0):
    """Lienzo con barra vertical (solo si hace falta) que ocupa toda la ventana; devuelve el marco de dentro."""
    lienzo = tk.Canvas(ventana, bg=fondo, highlightthickness=0, bd=0, yscrollincrement=PASO)
    barra = barra_fina(tk, ventana, fondo, lienzo.yview)
    dentro = tk.Frame(lienzo, bg=fondo, padx=padx, pady=pady)
    item = lienzo.create_window((0, 0), window=dentro, anchor="nw")
    lienzo.configure(yscrollcommand=barra.set)
    lienzo.pack(side="left", fill="both", expand=True)

    def ajustar(_e=None):
        lienzo.itemconfigure(item, width=max(lienzo.winfo_width(), dentro.winfo_reqwidth()))
        lienzo.configure(scrollregion=(0, 0, dentro.winfo_reqwidth(), dentro.winfo_reqheight()))
        cabe = dentro.winfo_reqheight() <= lienzo.winfo_height() + 1
        if cabe and barra.winfo_ismapped():
            barra.pack_forget(); lienzo.yview_moveto(0)
        elif not cabe and not barra.winfo_ismapped():
            barra.pack(side="right", fill="y", before=lienzo)

    resto = [0.0]                                             # píxeles del panel táctil aún sin mover

    def mover(px):
        """Baja (px > 0) o sube la hoja px píxeles; lo que no llega a un paso se guarda para el siguiente."""
        if not barra.winfo_ismapped():
            return
        resto[0] += px
        pasos = int(resto[0] / PASO)
        if pasos:
            resto[0] -= pasos * PASO
            lienzo.yview_scroll(pasos, "units")

    def rueda(e):
        if getattr(e, "num", None) in (4, 5):                 # Linux
            mover((-1 if e.num == 4 else 1) * 3 * PASO)
            return
        d = int(getattr(e, "delta", 0) or 0)
        if abs(d) >= 120 or os.name == "nt":                  # Tk 9 y Windows: múltiplos de 120 por muesca
            mover(-d / 120 * 3 * PASO)
        else:                                                 # Tk 8.6 en Mac: deltas pequeños
            mover(-d * PASO)

    def tactil(e):
        """<TouchpadScroll> de Tk 9 (dos dedos en el panel táctil del Mac): %D lleva dx y dy en píxeles."""
        d = int(getattr(e, "delta", 0) or 0)
        dy = d & 0xFFFF
        dy = dy - 0x10000 if dy >= 0x8000 else dy
        mover(-dy)

    dentro.bind("<Configure>", ajustar)
    lienzo.bind("<Configure>", ajustar)
    # La ventana está en la lista de eventos de todo lo que tiene dentro: la rueda funciona
    # encima de cualquier texto o botón de esta ventana y no mueve las otras.
    top = ventana.winfo_toplevel()
    for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        top.bind(ev, rueda, add="+")
    try:                                                      # solo existe en Tk 9 (la app de Mac lo lleva)
        top.bind("<TouchpadScroll>", tactil, add="+")
    except tk.TclError:
        pass
    return dentro


def zona_libre(ventana):
    """(x, y, ancho, alto) de la pantalla sin barra de tareas / Dock / barra de menús."""
    sw, sh = ventana.winfo_screenwidth(), ventana.winfo_screenheight()
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            rc = wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0):   # SPI_GETWORKAREA
                # Las medidas de Windows van en píxeles reales; las de Tk pueden ir escaladas: se pasa a las de Tk.
                fx = sw / max(1, ctypes.windll.user32.GetSystemMetrics(0))
                fy = sh / max(1, ctypes.windll.user32.GetSystemMetrics(1))
                return (int(rc.left * fx), int(rc.top * fy),
                        int((rc.right - rc.left) * fx), int((rc.bottom - rc.top) * fy))
        except Exception:
            pass
        return 0, 0, sw, sh - 48
    if sys.platform == "darwin":
        return 0, 25, sw, sh - 25 - 80                        # barra de menús arriba, Dock abajo (si está)
    return 0, 0, sw, sh - 48


def encajar(ventana, marco, ancho: int, alto: int, ancho_min: int = 0, alto_min: int = 0, centrar: bool = True):
    """Da a la ventana el tamaño que pide su contenido (al menos ancho x alto) sin pasar de la pantalla libre."""
    ventana.update_idletasks()
    x0, y0, zw, zh = zona_libre(ventana)
    marco_ventana = 40                                        # barra de título y bordes que pone el sistema
    pide_w = marco.winfo_reqwidth() + 2
    pide_h = marco.winfo_reqheight() + 2
    w = min(max(pide_w, ancho), zw - 16)
    h = min(max(pide_h, alto), zh - marco_ventana)
    geo = f"{w}x{h}"
    if centrar:
        geo += f"+{x0 + max(0, (zw - w) // 2)}+{y0 + max(0, (zh - marco_ventana - h) // 2)}"
    ventana.geometry(geo)
    ventana.minsize(min(ancho_min or w, w), min(alto_min or 320, h))
    ventana.resizable(True, True)
    return w, h
