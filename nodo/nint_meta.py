"""Próxima meta de la red, botón «Compartir» y aviso «La red definitiva ya está en marcha» (ventana Mac y Windows).

Lo que dicen las tarjetas sale de https://nint.ch/descargas/app-avisos.json, para cambiarlo sin sacar otra
versión de la app (si no se puede leer, la meta usa el texto de abajo y el aviso no sale). Formato:

  {"hito":      {"modelo": "GPT-OSS 120B", "empresa": "OpenAI", "laptops": 12,
                 "enlace": {"en": "https://nint.ch/network#milestones", "es": "https://nint.ch/es/red#hitos"}},
   "aviso_red": {"id": "red-definitiva", "desde": "2026-12-17T11:00:00Z",
                 "titulo": {"en": "...", "es": "..."}, "texto": {"en": "...", "es": "..."}},
   "compartir": {"en": "https://nint.ch/node", "es": "https://nint.ch/es/nodo"}}

Cada campo es opcional: lo que falta toma el valor de aquí. "hito": null quita la tarjeta de la meta;
sin "aviso_red" (o antes de "desde") no hay aviso. El aviso se cierra con «Entendido» y no vuelve (por "id").
El botón «Compartir» lleva el enlace a la página para hacerse nodo con el código de invitación del nodo; no
promete nada a cambio (normas de la Microsoft Store).
"""
import datetime as dt
import json
import threading
import time
import urllib.parse
import urllib.request
import webbrowser

AVISOS_URL = "https://nint.ch/descargas/app-avisos.json"
AVISOS_CADA = 3600                                      # s entre lecturas
AVISOS_MAX = 64 * 1024

HITO = {"modelo": "GPT-OSS 120B", "empresa": "OpenAI", "laptops": 12,
        "enlace": {"en": "https://nint.ch/network#milestones", "es": "https://nint.ch/es/red#hitos"}}
COMPARTIR = {"en": "https://nint.ch/node", "es": "https://nint.ch/es/nodo"}

TEXTOS = {
    "en": {
        "goal_title": "NEXT GOAL",
        "goal": "Audit {m}{by}. It takes about {n} nodes switched on at the same time.",
        "goal_by": ", by {e}",
        "goal_now": "The network has {k} nodes today, but not all of them are on at once.",
        "goal_invite": "Invite anyone you like: every new computer brings the goal closer.",
        "goal_see": "See all the goals",
        "share": "Share", "share_copy": "Copy message", "share_copied": "Message copied", "share_email": "Email",
        "share_subject": "Help test AI with NINT",
        "share_msg": "I'm helping test artificial intelligence with NINT: my computer does it by itself, in the "
                     "background. Join too: {url}\nMy invitation code: {c}",
        "share_msg_nocode": "I'm helping test artificial intelligence with NINT: my computer does it by itself, in the "
                            "background. Join too: {url}",
        "live_title": "The real network is now live",
        "live": "It started from zero for everyone, founders too: NINT from the first round don't carry over, so your "
                "balance starts at 0 and grows with your node's work. Your founder number and your invitations stay.",
        "live_ok": "Got it",
    },
    "es": {
        "goal_title": "PRÓXIMA META",
        "goal": "Auditar {m}{by}. Para eso hacen falta unos {n} nodos encendidos al mismo tiempo.",
        "goal_by": ", de {e}",
        "goal_now": "Hoy la red tiene {k} nodos, pero no todos están encendidos a la vez.",
        "goal_invite": "Invita a quien quieras: cada computadora nueva acerca la meta.",
        "goal_see": "Ver todas las metas",
        "share": "Compartir", "share_copy": "Copiar mensaje", "share_copied": "Mensaje copiado", "share_email": "Correo",
        "share_subject": "Ayuda a poner a prueba la IA con NINT",
        "share_msg": "Estoy ayudando a poner a prueba la inteligencia artificial con NINT: mi computadora lo hace "
                     "sola, en segundo plano. Súmate tú también: {url}\nMi código de invitación: {c}",
        "share_msg_nocode": "Estoy ayudando a poner a prueba la inteligencia artificial con NINT: mi computadora lo "
                            "hace sola, en segundo plano. Súmate tú también: {url}",
        "live_title": "La red real ya está en marcha",
        "live": "Empezó desde cero para todos, también para los fundadores: los NINT de la primera ronda no pasan, así "
                "que tu saldo empieza en 0 y crece con el trabajo de tu nodo. Tu número de fundador y tus "
                "invitaciones se mantienen.",
        "live_ok": "Entendido",
    },
}


def t(idioma: str, k: str) -> str:
    return TEXTOS.get(idioma, TEXTOS["en"]).get(k) or TEXTOS["en"][k]


def _txt(d, idioma: str) -> str:
    """Texto de un campo {"en": ..., "es": ...} (o una cadena) en el idioma de la ventana; si no, inglés."""
    if isinstance(d, str):
        return d
    if isinstance(d, dict):
        v = d.get(idioma) or d.get("en")
        return v if isinstance(v, str) else ""
    return ""


def _https_nint(u) -> bool:
    return isinstance(u, str) and u.startswith("https://nint.ch/") and len(u) < 300 and not any(c.isspace() for c in u)


def traer(url: str = AVISOS_URL) -> dict | None:
    """Lee app-avisos.json; None si no responde o no es un objeto JSON."""
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            d = json.loads(resp.read(AVISOS_MAX + 1)[:AVISOS_MAX])
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def hito(datos, idioma: str, nodos=None) -> tuple[str, str] | None:
    """(texto, enlace) de la próxima meta, o None si la red la quitó ("hito": null)."""
    h = HITO
    if isinstance(datos, dict) and "hito" in datos:
        if datos["hito"] is None:
            return None
        if isinstance(datos["hito"], dict):
            h = dict(HITO, **datos["hito"])
    modelo, n = _txt(h.get("modelo"), idioma), h.get("laptops")
    if not modelo or not isinstance(n, int) or isinstance(n, bool) or not 1 < n < 100000:
        h = HITO
        modelo, n = h["modelo"], h["laptops"]
    emp = _txt(h.get("empresa"), idioma)
    texto = t(idioma, "goal").format(m=modelo, by=t(idioma, "goal_by").format(e=emp) if emp else "", n=n)
    if isinstance(nodos, int) and not isinstance(nodos, bool) and nodos > 0:
        texto += " " + t(idioma, "goal_now").format(k=nodos)
    texto += "\n" + t(idioma, "goal_invite")
    enlace = _txt(h.get("enlace"), idioma)
    return texto, enlace if _https_nint(enlace) else _txt(HITO["enlace"], idioma)


def encoger(sitio):
    """Un marco de Tk que se queda sin nada dentro conserva su último tamaño (deja un hueco en la ventana):
    se le pide 1 píxel para que vuelva a ocupar nada; al meterle algo otra vez crece solo."""
    sitio.configure(height=1, width=1)


def aviso_red(datos, idioma: str, ahora: dt.datetime | None = None) -> tuple[str, str, str] | None:
    """(id, título, texto) del aviso «la red definitiva ya está en marcha», o None (sin aviso o aún no toca)."""
    a = datos.get("aviso_red") if isinstance(datos, dict) else None
    if not isinstance(a, dict):
        return None
    try:
        desde = dt.datetime.fromisoformat(str(a.get("desde")).replace("Z", "+00:00"))
        if desde.tzinfo is None:
            desde = desde.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None
    if (ahora or dt.datetime.now(dt.timezone.utc)) < desde:
        return None
    ident = str(a.get("id") or a.get("desde"))[:80]
    return ident, _txt(a.get("titulo"), idioma) or t(idioma, "live_title"), _txt(a.get("texto"), idioma) or t(idioma, "live")


def enlace_invitacion(datos, idioma: str, codigo: str | None) -> str:
    base = _txt((datos or {}).get("compartir") if isinstance(datos, dict) else None, idioma)
    if not _https_nint(base):
        base = _txt(COMPARTIR, idioma)
    codigo = "".join(c for c in (codigo or "") if c.isalnum())[:16]
    return base + ("?" + urllib.parse.urlencode({"invite": codigo}) if codigo else "")


def mensaje(datos, idioma: str, codigo: str | None) -> tuple[str, str]:
    """(mensaje para compartir, enlace) con el código de invitación del nodo (los 8 primeros de su clave)."""
    url = enlace_invitacion(datos, idioma, codigo)
    c = (codigo or "")[:8]
    return (t(idioma, "share_msg").format(url=url, c=c) if c else t(idioma, "share_msg_nocode").format(url=url)), url


def destinos(idioma: str, texto: str, url: str) -> list[tuple[str, str]]:
    """Dónde compartir: (nombre, dirección que se abre en el navegador o en el programa de correo)."""
    q = urllib.parse.quote
    return [("WhatsApp", "https://wa.me/?text=" + q(texto)),
            ("Telegram", "https://t.me/share/url?url=" + q(url) + "&text=" + q(texto.replace(url, "").strip())),
            (t(idioma, "share_email"), "mailto:?subject=" + q(t(idioma, "share_subject")) + "&body=" + q(texto)),
            ("X", "https://x.com/intent/post?text=" + q(texto))]


class Tarjetas:
    """Las dos tarjetas en la ventana. ui: etiqueta, boton, tarjeta, colores (NEGRO, PANEL, GRIS, ORO, BLANCO,
    BORDE); idioma() -> "en"|"es"; estado() -> dict con "clave" y "nodos_red"; ajustes()/poner_ajuste(**k)."""

    def __init__(self, tk, raiz, ui, idioma, estado, ajustes, poner_ajuste, log=lambda _t: None):
        self.tk, self.r, self.ui = tk, raiz, ui
        self.idioma, self.estado, self.ajustes, self.poner_ajuste, self.log = idioma, estado, ajustes, poner_ajuste, log
        self.datos = None
        self.copiado_hasta = 0.0
        self.w = {}

    def empezar(self):
        """Hilo aparte que lee app-avisos.json al abrir y cada hora."""
        def bucle():
            while True:
                d = traer()
                if d is not None:
                    self.datos = d
                time.sleep(AVISOS_CADA)
        threading.Thread(target=bucle, daemon=True).start()

    # ---- montar (dentro de construir() de la ventana)
    def montar_aviso(self, cuerpo):
        tk, C = self.tk, self.ui["colores"]
        L = self.idioma()
        sitio = self.w["aviso_sitio"] = tk.Frame(cuerpo, bg=C["NEGRO"]); sitio.pack(fill="x")
        if self.ui.get("estilo"):                       # tarjeta redondeada con borde dorado (nint_estilo)
            card = self.w["aviso"] = self.ui["tarjeta"](sitio, borde=self.ui["estilo"].mezcla_oro, padx=18, pady=14)
        else:
            card = self.w["aviso"] = tk.Frame(sitio, bg=C["PANEL"], highlightthickness=1, highlightbackground=C["ORO"],
                                              padx=14, pady=10)
        self.w["aviso_titulo"] = self.ui["etiqueta"](card, "", 11, C["ORO"], "bold"); self.w["aviso_titulo"].pack(anchor="w")
        if self.ui.get("estilo"):
            self.w["aviso_titulo"].configure(font=self.ui["estilo"].Ft(16, "normal"))
        self.w["aviso_texto"] = self.ui["etiqueta"](card, "", 10, C["BLANCO"], wraplength=640, justify="left")
        self.w["aviso_texto"].pack(anchor="w", pady=(4, 10))
        self.ui["boton"](card, t(L, "live_ok"), self.cerrar_aviso, primario=True).pack(anchor="w")

    def montar_hito(self, cuerpo):
        tk, C = self.tk, self.ui["colores"]
        L = self.idioma()
        sitio = self.w["hito_sitio"] = tk.Frame(cuerpo, bg=C["NEGRO"]); sitio.pack(fill="x")
        card = self.w["hito"] = self.ui["tarjeta"](sitio, padx=18, pady=14)
        self.ui["etiqueta"](card, t(L, "goal_title"), 8, C.get("ORO_SUAVE", C["ORO"]), "bold").pack(anchor="w")
        self.w["hito_texto"] = self.ui["etiqueta"](card, "", 10, C["BLANCO"], wraplength=640, justify="left")
        self.w["hito_texto"].pack(anchor="w", pady=(6, 10))
        fila = tk.Frame(card, bg=C["PANEL"]); fila.pack(fill="x")
        self.w["compartir"] = self.ui["boton"](fila, t(L, "share") + "  ↗", self.abrir_menu, primario=True)
        self.w["compartir"].pack(side="left")
        ver = self.ui["etiqueta"](fila, t(L, "goal_see") + "  →", 10, C["ORO"], cursor="hand2")
        ver.pack(side="left", padx=(14, 0))
        ver.bind("<Button-1>", lambda _e: webbrowser.open(self.w.get("hito_url") or _txt(HITO["enlace"], self.idioma())))

    # ---- refresco (dentro de refrescar() de la ventana, una vez por segundo)
    def refrescar(self):
        if not self.w:
            return
        L, e = self.idioma(), self.estado() or {}
        av = aviso_red(self.datos, L)
        if av and av[0] != self.ajustes().get("aviso_red_visto"):
            self.w["aviso_titulo"].config(text=av[1]); self.w["aviso_texto"].config(text=av[2])
            if not self.w["aviso"].winfo_manager():
                self.w["aviso"].pack(fill="x", pady=(0, 12))
        elif self.w["aviso"].winfo_manager():
            self.w["aviso"].pack_forget(); encoger(self.w["aviso_sitio"])
        h = hito(self.datos, L, e.get("nodos_red"))
        if h:
            self.w["hito_texto"].config(text=h[0]); self.w["hito_url"] = h[1]
            if not self.w["hito"].winfo_manager():
                self.w["hito"].pack(fill="x", pady=(12, 0))
        elif self.w["hito"].winfo_manager():
            self.w["hito"].pack_forget(); encoger(self.w["hito_sitio"])
        self.w["compartir"].config(text=t(L, "share_copied") if time.time() < self.copiado_hasta else t(L, "share") + "  ↗")

    # ---- acciones
    def cerrar_aviso(self):
        av = aviso_red(self.datos, self.idioma())
        if av:
            self.poner_ajuste(aviso_red_visto=av[0])
        self.refrescar()

    def mensaje(self) -> tuple[str, str]:
        clave = (self.estado() or {}).get("clave") or ""
        return mensaje(self.datos, self.idioma(), clave[:8] if clave else None)

    def copiar(self):
        texto, _url = self.mensaje()
        self.r.clipboard_clear(); self.r.clipboard_append(texto); self.r.update()
        self.copiado_hasta = time.time() + 2.5
        self.refrescar()

    def abrir_menu(self):
        L = self.idioma()
        texto, url = self.mensaje()
        m = self.ui["estilo"].menu(self.r) if self.ui.get("estilo") else self.tk.Menu(self.r, tearoff=0)
        m.add_command(label=t(L, "share_copy"), command=self.copiar)
        m.add_separator()
        for nombre, direccion in destinos(L, texto, url):
            m.add_command(label=nombre, command=lambda d=direccion: self._abrir(d))
        b = self.w["compartir"]
        try:
            m.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
        finally:
            m.grab_release()

    def _abrir(self, direccion: str):
        try:
            webbrowser.open(direccion)
        except Exception as exc:
            self.log(f"compartir: {type(exc).__name__}: {exc}")
            self.copiar()
