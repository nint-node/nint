"""Ventana «Firmar versión» de la app NINT (Mac y Windows): publicar código nuevo entre varias personas.

Cada versión del código que bajan los nodos sale de GitHub (rama main). El servidor la prepara, pero no puede
publicarla solo: hace falta la firma de Sebastian o la de las otras dos personas con llave juntas. Esta pantalla:
  - enseña tu llave de firma (sale de la llave de tu nodo; pásasela a quien mantiene la lista de llaves);
  - si eres una de las personas que firman y hay una versión esperando, tu app la ha comparado ella misma con
    GitHub; si coincide, la firmas con un botón. Si no coincide, no se puede firmar.

Solo la pantalla: quien llama pasa enviar(args) -> dict, que ejecuta «nint_cofirma.py revisar» o
«nint_cofirma.py firmar [--aceptar-datos]» (con --datos y --url) DESDE EL PAQUETE DE LA APP y devuelve su
última línea JSON.
"""
import threading

TEXTOS = {
    "es": {
        "title": "Firmar versión",
        "intro": "Una versión nueva del código solo llega a los nodos cuando la firman varias personas. "
                 "Tu app la compara antes con GitHub; tú solo pulsas «Firmar» si coincide.",
        "tu_llave": "Tu llave de firma",
        "copiar": "Copiar", "copiada": "Copiada",
        "no_firmante": "Todavía no estás en la lista de quienes firman. Si te lo han pedido, pasa esta llave a "
                       "Sebastian. Puedes cerrar esta ventana.",
        "nada": "Eres una de las personas que firman. Ahora no hay ninguna versión esperando.",
        "sin_servicio": "El servidor todavía no prepara versiones para firmar. Vuelve más tarde.",
        "nueva": "Hay una versión nueva esperando. Coincide con GitHub.",
        "no_coincide": "No firmes: esta versión NO coincide con GitHub.",
        "cambios": "Qué cambia",
        "datos": "También cambian datos de la red, que no están en GitHub:",
        "acepto": "Lo he mirado y estoy de acuerdo con estos cambios",
        "firmas": "Firmas: {n} de {u}",
        "ya": "Ya la firmaste. Faltan {f} firma(s) de otras personas.",
        "firmar": "Firmar",
        "firmando": "Firmando…",
        "publicada": "Firmada. Ya tiene las firmas que hacen falta: los nodos la recibirán en unos minutos.",
        "guardada": "Firmada. Faltan {f} firma(s) de otras personas.",
        "falta_hist": "Firmada. Durante el cambio también hace falta la firma de Sebastian.",
        "error": "No se pudo firmar: {d}",
        "red": "No hay conexión con la red. Prueba en un rato.",
        "cargando": "Comparando con GitHub…",
    },
    "en": {
        "title": "Sign version",
        "intro": "A new version of the code only reaches the nodes once several people sign it. "
                 "Your app first compares it with GitHub; you only press “Sign” if it matches.",
        "tu_llave": "Your signing key",
        "copiar": "Copy", "copiada": "Copied",
        "no_firmante": "You are not on the list of signers yet. If you were asked to, send this key to "
                       "Sebastian. You can close this window.",
        "nada": "You are one of the signers. There is no version waiting right now.",
        "sin_servicio": "The server does not prepare versions for signing yet. Check again later.",
        "nueva": "A new version is waiting. It matches GitHub.",
        "no_coincide": "Do not sign: this version does NOT match GitHub.",
        "cambios": "What changes",
        "datos": "Network data that is not on GitHub also changes:",
        "acepto": "I have looked at these changes and agree",
        "firmas": "Signatures: {n} of {u}",
        "ya": "You already signed it. {f} more signature(s) from other people needed.",
        "firmar": "Sign",
        "firmando": "Signing…",
        "publicada": "Signed. It has all the signatures it needs: nodes will get it within minutes.",
        "guardada": "Signed. {f} more signature(s) from other people needed.",
        "falta_hist": "Signed. During the transition Sebastian's signature is needed too.",
        "error": "Could not sign: {d}",
        "red": "No connection to the network. Try again later.",
        "cargando": "Comparing with GitHub…",
    },
}


def mensaje_firma(d: dict, L: dict) -> tuple[str, str]:
    """Texto y color (clave de nint_estilo) para la respuesta de «firmar-version»."""
    if d.get("estado") == "publicada":
        return L["publicada"], "VERDE"
    if d.get("estado") == "guardada":
        if d.get("falta_historica") and not d.get("faltan"):
            return L["falta_hist"], "VERDE"
        return L["guardada"].format(f=d.get("faltan", 1)), "VERDE"
    if d.get("error") == "red" or d.get("sin_servicio"):
        return L["red"], "ROJO"
    det = d.get("detalle") or ", ".join(d.get("fallos") or []) or str(d.get("error", "?"))
    return L["error"].format(d=str(det)[:200]), "ROJO"


def abrir(tk, E, secundaria, idioma: str, enviar, log=lambda _t: None):
    """E: nint_estilo.Estilo; secundaria(titulo) -> (ventana, marco), como en la ventana principal."""
    import nint_estilo as NE
    L = TEXTOS.get(idioma, TEXTOS["en"])
    top, v = secundaria(L["title"])
    tk.Label(v, text=L["intro"], bg=NE.NEGRO, fg=NE.GRIS, font=E.F(10), wraplength=500,
             justify="left").pack(anchor="w")
    cuerpo = tk.Frame(v, bg=NE.NEGRO); cuerpo.pack(fill="x", pady=(14, 0))
    tk.Label(cuerpo, text=L["cargando"], bg=NE.NEGRO, fg=NE.GRIS, font=E.F(10)).pack(anchor="w")

    def texto(padre, t, color=None, tam=10, **kw):
        lab = tk.Label(padre, text=t, bg=NE.NEGRO, fg=color or NE.BLANCO, font=E.F(tam), wraplength=500,
                       justify="left", **kw)
        lab.pack(anchor="w", pady=(6, 0))
        return lab

    def pintar(d: dict):
        for h in cuerpo.winfo_children():
            h.destroy()
        yo = d.get("mi_llave") or ""
        if yo:
            E.seccion(cuerpo, L["tu_llave"]).pack(anchor="w", pady=(4, 6))
            fila = tk.Frame(cuerpo, bg=NE.NEGRO); fila.pack(anchor="w", fill="x")
            caja, _ent = E.campo(fila, ancho=66, texto=yo, solo_leer=True, fuente=E.Fm(9))
            caja.pack(anchor="w", fill="x")
            b = None

            def copiar():
                top.clipboard_clear(); top.clipboard_append(yo)
                b.config(text=L["copiada"])
            b = E.boton(fila, L["copiar"], copiar); b.pack(anchor="w", pady=(6, 0))
        if d.get("error") == "red" and not yo:
            return texto(cuerpo, L["red"], NE.ROJO)
        if not d.get("soy_firmante"):
            return texto(cuerpo, L["no_firmante"], NE.GRIS)
        if d.get("sin_servicio"):
            return texto(cuerpo, L["sin_servicio"], NE.GRIS)
        if not d.get("pendiente"):
            return texto(cuerpo, L["nada"], NE.GRIS)
        if not d.get("coincide"):
            texto(cuerpo, L["no_coincide"], NE.ROJO, 11)
            for f in (d.get("fallos") or [])[:5]:
                texto(cuerpo, "· " + str(f)[:200], NE.GRIS, 9)
            return
        texto(cuerpo, L["nueva"], NE.VERDE, 11)
        texto(cuerpo, L["firmas"].format(n=d.get("firmadas", 0), u=d.get("umbral", 2)), NE.GRIS, 9)
        if d.get("novedades"):
            E.seccion(cuerpo, L["cambios"]).pack(anchor="w", pady=(14, 4))
            for n in d["novedades"][-12:]:
                texto(cuerpo, "· " + n, NE.BLANCO, 9)
        acepto = tk.BooleanVar(value=False)
        if d.get("cambios_datos"):
            texto(cuerpo, L["datos"], NE.ORO, 10)
            for c in d["cambios_datos"]:
                texto(cuerpo, f"· {c.get('fichero')}: {', '.join(c.get('claves') or [])[:200]}", NE.BLANCO, 9)
            tk.Checkbutton(cuerpo, text=L["acepto"], variable=acepto, bg=NE.NEGRO, fg=NE.BLANCO,
                           selectcolor=NE.FONDO2, activebackground=NE.NEGRO, activeforeground=NE.BLANCO,
                           font=E.F(10)).pack(anchor="w", pady=(8, 0))
        if d.get("ya_firmada"):
            return texto(cuerpo, L["ya"].format(f=d.get("faltan", 1)), NE.GRIS)
        fb = tk.Frame(cuerpo, bg=NE.NEGRO); fb.pack(anchor="w", pady=(14, 0))
        aviso = texto(cuerpo, "", NE.GRIS, 9)

        def firmar():
            if d.get("cambios_datos") and not acepto.get():
                return aviso.config(text=L["acepto"] + " ☐", fg=NE.ORO)
            aviso.config(text=L["firmando"], fg=NE.GRIS)
            args = ["firmar"] + (["--aceptar-datos"] if d.get("cambios_datos") else [])

            def trabajo():
                try:
                    r = enviar(args) or {}
                except Exception as exc:
                    log(f"firmar: {type(exc).__name__}: {exc}"); r = {"error": "red"}
                t, color = mensaje_firma(r, L)
                top.after(0, lambda: aviso.config(text=t, fg=getattr(NE, color)))
            threading.Thread(target=trabajo, daemon=True).start()
        E.boton(fb, L["firmar"], firmar, primario=True).pack(side="left")

    def cargar():
        try:
            d = enviar(["revisar"]) or {}
        except Exception as exc:
            log(f"revisar: {type(exc).__name__}: {exc}"); d = {"error": "red"}
        top.after(0, lambda: pintar(d))
    threading.Thread(target=cargar, daemon=True).start()
    return top
