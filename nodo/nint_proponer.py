"""Ventana «Proponer» de la app NINT (Mac y Windows): abrir una votación de toda la red.

Solo la pantalla: quien llama pasa enviar(args) -> dict, que ejecuta «nint_app.py proponer …» (firma con la
llave del nodo y lo manda al buzón; ver nint_app.py) y devuelve su última línea JSON. Respuestas:
  {"estado": "guardado", "id": …, "dias_votacion": 7}   enviada
  {"error": "sin_peso"}                                  el nodo aún no tiene depósito propio (no se envía nada)
  {"error": "datos", "detalle": "…"}                     falta algo o no es válido
  {"error": <código> | "red"}                            el buzón no respondió
"""
import threading

MAX_MOTIVO = 280

TEXTOS = {
    "es": {
        "title": "Proponer una votación",
        "intro": "Cualquier nodo con depósito propio puede proponer un cambio. Vota toda la red durante una semana; "
                 "si se aprueba, se aplica 3 días después.",
        "kind": "Qué propones",
        "pago": "Pago", "pago_d": "Pagar desde la tesorería común",
        "moneda": "Moneda", "moneda_d": "Aceptar una moneda de pago",
        "app": "App", "app_d": "Nueva versión de la app",
        "generador": "Generador", "generador_d": "Nueva versión del generador de pruebas",
        "para": "Cartera que recibe (nint1…)", "nint": "Cuántos NINT",
        "denom": "Moneda (ibc/…). Con «-» delante, se deja de aceptar",
        "version": "Versión", "huella": "Huella SHA256 de su SHA256SUMS",
        "motivo": "Por qué (lo leerá toda la red)",
        "send": "Enviar propuesta", "sending": "Enviando…",
        "ok": "Propuesta enviada. La votación dura una semana; si se aprueba, se aplica 3 días después.",
        "sin_peso": "Podrás proponer cuando tu nodo tenga depósito propio: se forma solo con parte de lo que cobra.",
        "datos": "Falta algo: {d}", "net": "No se pudo conectar con la red. Prueba en un rato.",
        "rechazo": "La red no aceptó la propuesta: {d}",
        "no_disponible": "Este nodo aún no puede enviar propuestas: llega solo con la próxima actualización del código.",
        "nint_bad": "Escribe cuántos NINT con números (por ejemplo 250).",
    },
    "en": {
        "title": "Propose a vote",
        "intro": "Any node with its own deposit can propose a change. The whole network votes for one week; "
                 "if it passes, it takes effect 3 days later.",
        "kind": "What you propose",
        "pago": "Payment", "pago_d": "Pay from the common treasury",
        "moneda": "Currency", "moneda_d": "Accept a payment currency",
        "app": "App", "app_d": "New version of the app",
        "generador": "Generator", "generador_d": "New version of the test generator",
        "para": "Receiving wallet (nint1…)", "nint": "How many NINT",
        "denom": "Currency (ibc/…). With “-” in front, it stops being accepted",
        "version": "Version", "huella": "SHA256 fingerprint of its SHA256SUMS",
        "motivo": "Why (the whole network will read it)",
        "send": "Send proposal", "sending": "Sending…",
        "ok": "Proposal sent. Voting lasts one week; if it passes, it takes effect 3 days later.",
        "sin_peso": "You can propose once your node has its own deposit: it builds up by itself from part of what it earns.",
        "datos": "Something is missing: {d}", "net": "Couldn't reach the network. Try again in a while.",
        "rechazo": "The network didn't accept the proposal: {d}",
        "no_disponible": "This node can't send proposals yet: it arrives by itself with the next code update.",
        "nint_bad": "Write how many NINT using digits (for example 250).",
    },
}

CAMPOS = {"pago": ("para", "nint"), "moneda": ("denom",), "app": ("version", "huella"),
          "generador": ("version", "huella")}


def abrir(tk, E, secundaria, idioma: str, enviar, log=lambda _t: None):
    """E: nint_estilo.Estilo; secundaria(titulo) -> (ventana, marco), como en la ventana principal."""
    import nint_estilo as NE
    L = TEXTOS.get(idioma, TEXTOS["en"])
    top, v = secundaria(L["title"])
    tk.Label(v, text=L["intro"], bg=NE.NEGRO, fg=NE.GRIS, font=E.F(10), wraplength=500,
             justify="left").pack(anchor="w")
    st = {"tipo": "pago", "entradas": {}, "botones": {}}

    E.seccion(v, L["kind"]).pack(anchor="w", pady=(18, 8))
    fila = tk.Frame(v, bg=NE.NEGRO); fila.pack(anchor="w")
    desc = tk.Label(v, text="", bg=NE.NEGRO, fg=NE.ORO, font=E.F(10)); desc.pack(anchor="w", pady=(8, 0))
    datos = tk.Frame(v, bg=NE.NEGRO); datos.pack(fill="x")

    def elegir(tipo):
        st["tipo"] = tipo
        for k, b in st["botones"].items():
            b.config(estilo=E.ESTILOS["primario" if k == tipo else "normal"])
        desc.config(text=L[tipo + "_d"])
        for h in datos.winfo_children():
            h.destroy()
        st["entradas"] = {}
        for c in CAMPOS[tipo]:
            E.seccion(datos, L[c]).pack(anchor="w", pady=(14, 6))
            caja, ent = E.campo(datos, ancho=12 if c == "nint" else 52, fuente=E.Fm(10))
            caja.pack(anchor="w", fill=None if c == "nint" else "x")
            st["entradas"][c] = ent
    for i, tipo in enumerate(("pago", "moneda", "app", "generador")):
        b = E.boton(fila, L[tipo], lambda t=tipo: elegir(t))
        b.pack(side="left", padx=(0 if i == 0 else 8, 0)); st["botones"][tipo] = b

    E.seccion(v, L["motivo"]).pack(anchor="w", pady=(18, 6))
    caja = E.tarjeta(v, fondo=NE.FONDO2, radio=10, padx=12, pady=8); caja.pack(fill="x")
    motivo = tk.Text(caja, height=4, width=56, wrap="word", bd=0, highlightthickness=0, relief="flat",
                     bg=NE.FONDO2, fg=NE.BLANCO, insertbackground=NE.ORO, selectbackground=NE.ORO2,
                     font=E.F(10), padx=0, pady=0)
    motivo.pack(fill="x")
    cuenta = tk.Label(v, text=f"0 / {MAX_MOTIVO}", bg=NE.NEGRO, fg=NE.TENUE, font=E.Fm(9))
    cuenta.pack(anchor="e", pady=(4, 0))

    def contar(_e=None):
        n = len(motivo.get("1.0", "end-1c"))
        cuenta.config(text=f"{n} / {MAX_MOTIVO}", fg=NE.ROJO if n > MAX_MOTIVO else NE.TENUE)
    motivo.bind("<KeyRelease>", contar)
    motivo.bind("<FocusIn>", lambda _e: E.pintar(caja, NE.FONDO2, NE.ORO2), add="+")
    motivo.bind("<FocusOut>", lambda _e: E.pintar(caja, NE.FONDO2, NE.BORDE), add="+")

    fb = tk.Frame(v, bg=NE.NEGRO); fb.pack(anchor="w", fill="x", pady=(12, 0))
    aviso = tk.Label(v, text="", bg=NE.NEGRO, fg=NE.GRIS, font=E.F(9), wraplength=500, justify="left")
    aviso.pack(anchor="w", pady=(10, 0))

    def decir(texto, color):
        try:
            aviso.config(text=texto, fg=color)
        except Exception:
            pass

    def mandar():
        tipo = st["tipo"]
        args = ["proponer", "--tipo", tipo, "--motivo", motivo.get("1.0", "end-1c").strip()[:MAX_MOTIVO]]
        for c, ent in st["entradas"].items():
            x = ent.get().strip()
            if c == "nint" and x:
                try:
                    float(x.replace(",", "."))
                except ValueError:
                    return decir(L["nint_bad"], NE.ROJO)
                x = x.replace(",", ".")
            if x:
                args += ["--" + c, x]
        decir(L["sending"], NE.GRIS)

        def trabajo():
            try:
                d = enviar(args) or {}
            except Exception as exc:   # sin respuesta JSON: el nint_app.py de este nodo aún no tiene «proponer»
                log(f"proponer: {type(exc).__name__}: {exc}"); d = {"error": "no_disponible"}
            if d.get("estado") == "guardado" or (d.get("id") and not d.get("error")):
                res = (L["ok"], NE.VERDE)
            elif d.get("error") == "sin_peso":
                res = (L["sin_peso"], NE.ORO)
            elif d.get("error") == "datos":
                res = (L["datos"].format(d=d.get("detalle", "")), NE.ROJO)
            elif d.get("error") == "no_disponible":
                res = (L["no_disponible"], NE.ORO)
            elif isinstance(d.get("error"), int):   # el buzón respondió con un error: se dice cuál
                res = (L["rechazo"].format(d=str(d.get("detalle", d["error"]))[:160]), NE.ROJO)
            else:
                res = (L["net"], NE.ROJO)
            top.after(0, lambda: decir(*res))
        threading.Thread(target=trabajo, daemon=True).start()
    E.boton(fb, L["send"], mandar, primario=True).pack(side="left")
    elegir("pago")
    return top
